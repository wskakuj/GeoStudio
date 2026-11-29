/* Host keep-alive frames: each editor owns its camera, UI and scoped API. */
(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  const token=document.querySelector('meta[name="api-token"]').content;
  const tabs=new Map();
  let active=null, limit=10, creating=false, errorTimer=null, ready=false, accessActive=true;
  async function request(path,options={}) {
    const response=await fetch(path,{...options,headers:{
      "X-GeoStudio-Token":token,...(options.headers||{})},cache:"no-store"});
    if(!response.ok){
      const error=await response.json().catch(()=>({}));
      throw Error(error.detail||("HTTP "+response.status));
    }
    return response.json();
  }
  function error(message){
    $("tab-error").textContent=String(message);
    $("tab-error").hidden=false;
    clearTimeout(errorTimer);
    errorTimer=setTimeout(()=>$("tab-error").hidden=true,7000);
  }
  function getStatus(tab){
    try{return tab.frame.contentWindow.GeoStudioDocument?.status()||tab.status;}
    catch(_){return tab.status;}
  }
  function syncTheme(tab){
    const value=getStatus(tab).theme;
    if(value==="light"||value==="dark")document.documentElement.dataset.theme=value;
  }
  function updateControls(){
    $("add-tab").disabled=!ready||!accessActive||creating||tabs.size>=limit;
    $("tab-count").textContent=tabs.size+" / "+limit;
  }
  function select(id){
    if(!tabs.has(id))return;
    active=id;
    for(const [key,tab] of tabs){
      const selected=key===id;
      tab.node.classList.toggle("active",selected);
      tab.select.setAttribute("aria-selected",String(selected));
      tab.select.tabIndex=selected?0:-1;
      tab.frame.classList.toggle("active",selected);
      tab.frame.setAttribute("aria-hidden",String(!selected));
      tab.frame.inert=!selected;
    }
    const tab=tabs.get(id);
    tab.node.scrollIntoView({block:"nearest",inline:"nearest"});
    syncTheme(tab);
    // Keyboard shortcuts remain inside the active map editor, not the host.
    try{tab.frame.contentWindow.focus();}catch(_){}
  }
  function status(id,data){
    const tab=tabs.get(id);
    if(!tab)return;
    tab.status={...tab.status,...data};
    const name=tab.status.name||"Nowa mapa";
    tab.name.textContent=name;
    tab.select.title=name+(tab.status.dirty?" — niezapisane zmiany":"");
    tab.node.classList.toggle("dirty",!!tab.status.dirty);
    tab.node.classList.toggle("empty",!tab.status.loaded);
    tab.close.setAttribute("aria-label","Zamknij "+name);
    if(active===id)syncTheme(tab);
  }
  function append(id){
    const node=document.createElement("div");node.className="tab empty";
    const pick=document.createElement("button");pick.type="button";pick.className="tab-select";
    pick.setAttribute("role","tab");
    pick.setAttribute("aria-controls","editor-"+id);
    pick.addEventListener("click",()=>select(id));
    const dot=document.createElement("span");dot.className="tab-dot";dot.setAttribute("aria-hidden","true");
    const name=document.createElement("span");name.className="tab-name";name.textContent="Nowa mapa";
    pick.append(dot,name);
    pick.addEventListener("keydown",event=>{
      if(!["ArrowLeft","ArrowRight","Home","End"].includes(event.key))return;
      const keys=[...tabs.keys()],index=keys.indexOf(id);
      const next=event.key==="Home"?keys[0]:event.key==="End"?keys[keys.length-1]:
        keys[(index+(event.key==="ArrowRight"?1:-1)+keys.length)%keys.length];
      event.preventDefault();select(next);tabs.get(next).select.focus();
    });
    const close=document.createElement("button");close.type="button";close.className="tab-close";
    close.textContent="×";close.title="Zamknij zakładkę";
    close.setAttribute("aria-label","Zamknij nową mapę");
    close.addEventListener("click",()=>closeTab(id));
    node.append(pick,close);
    const frame=document.createElement("iframe");frame.className="editor-frame";
    frame.id="editor-"+id;frame.title="Edytor mapy";frame.setAttribute("allow","fullscreen");
    const tab={id,node,select:pick,close,name,frame,status:{loaded:false,dirty:false,theme:document.documentElement.dataset.theme}};
    // Register before loading: the editor sends its status to its parent.
    tab.loaded=new Promise(resolve=>frame.addEventListener("load",resolve,{once:true}));
    tabs.set(id,tab);
    frame.src="/document/"+encodeURIComponent(id);
    $("tab-list").append(node);$("editors").append(frame);
    updateControls();
    return tab;
  }
  async function newTab(openNative=false,file=null,style=null){
    if(!accessActive){error("Brak aktywnego dostępu. Zapisz otwarte mapy.");return false;}
    if(creating){error("Trwa otwieranie nowej zakładki.");return false;}
    if(tabs.size>=limit){error("Limit: "+limit+" otwarte mapy. Zamknij jedną zakładkę.");return false;}
    creating=true;updateControls();
    try{
      const {id}=await request("/api/documents",{method:"POST"});
      const tab=append(id);select(id);
      await tab.loaded;
      const editor=tab.frame.contentWindow.GeoStudioDocument;
      if(!editor)throw Error("Nie udało się uruchomić edytora zakładki.");
      if(file)await editor.openFile(file,style);
      else if(openNative)await editor.openPicker();
      return true;
    }catch(e){error(e.message);return false;}
    finally{creating=false;updateControls();}
  }
  async function closeTab(id){
    const tab=tabs.get(id);if(!tab)return;
    const snapshot=getStatus(tab);
    if(snapshot.busy){
      // Zablokowana zakładka nie może być ślepą uliczką: po potwierdzeniu
      // zamykamy ją mimo to, bo inaczej użytkownik zostaje bez wyjścia.
      const forced=window.confirm(
        "Mapa zgłasza trwającą operację.\n\n"+
        "Zamknąć zakładkę mimo to? Niezapisane zmiany przepadną.");
      if(!forced){error("Poczekaj na zakończenie operacji w tej mapie.");return;}
    }
    const dirty=!!snapshot.dirty;
    if(dirty&&!window.confirm("Mapa "+(snapshot.name||"")+" ma niezapisane zmiany. Zamknąć bez zapisu?"))return;
    tab.close.disabled=true;
    try{
      await request("/api/documents/"+encodeURIComponent(id)+"?discard="+(dirty?"true":"false"),{method:"DELETE"});
      const keys=[...tabs.keys()],index=keys.indexOf(id);
      tab.node.remove();tab.frame.remove();tabs.delete(id);
      if(active===id)active=null;
      if(!active&&tabs.size)select(keys[index+1]&&tabs.has(keys[index+1])?keys[index+1]:[...tabs.keys()].at(-1));
      updateControls();
      if(!tabs.size)await newTab();
    }catch(e){error(e.message);tab.close.disabled=false;}
  }

  // Kompaktowe okno aktualizacji: wersja + dwie akcje, bez ściany tekstu.
  function showUpdatePrompt(current,version){
    return new Promise(resolve=>{
      const overlay=document.createElement("div");
      overlay.className="update-overlay";
      overlay.innerHTML=`
        <div class="update-card" role="dialog" aria-modal="true" aria-labelledby="update-title">
          <div class="update-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
                 stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3v11m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>
            </svg>
          </div>
          <h2 id="update-title">Dostępna nowa wersja</h2>
          <p class="update-version">${version}</p>
          <p class="update-current">Pobierz zweryfikowaną aktualizację. Masz ${current}. Instalacja rozpocznie się po zamknięciu wszystkich okien GeoStudio.</p>
          <div class="update-actions">
            <button type="button" class="update-later">Nie teraz</button>
            <button type="button" class="update-install">Zainstaluj teraz</button>
          </div>
        </div>`;
      const close=answer=>{overlay.remove();document.removeEventListener("keydown",onKey);resolve(answer);};
      const onKey=event=>{if(event.key==="Escape")close(false);};
      overlay.querySelector(".update-later").addEventListener("click",()=>close(false));
      overlay.querySelector(".update-install").addEventListener("click",()=>close(true));
      overlay.addEventListener("click",event=>{if(event.target===overlay)close(false);});
      document.addEventListener("keydown",onKey);
      document.body.append(overlay);
      overlay.querySelector(".update-install").focus();
    });
  }
  function waitForBridge(timeout=4000){
    return new Promise(resolve=>{
      const started=Date.now();
      const tick=()=>{
        const bridge=window.pywebview?.api;
        if(bridge?.check_update)return resolve(bridge);
        if(Date.now()-started>timeout)return resolve(bridge||null);
        setTimeout(tick,120);
      };
      tick();
    });
  }
  async function initVersionBadge(){
    const badge=$("app-version");
    if(!badge)return;
    let version="",pending=null;
    try{
      const data=await request("/version");
      version=data.version||"";
      pending=data.update&&data.update.available?data.update:null;
    }catch(_){}
    badge.textContent="v"+(version||"—");
    badge.title="Wersja "+version+". Kliknij, aby sprawdzić aktualizacje.";
    let checking=false, staged=false;
    const runCheck=async(manual)=>{
      if(checking||staged||badge.disabled)return;
      checking=true;
      let installing=false;
      badge.classList.add("is-checking");badge.textContent="sprawdzam…";
      try{
        const bridge=await waitForBridge();
        if(!bridge?.check_update)throw Error("Mostek aplikacji nie jest gotowy. Spróbuj ponownie za chwilę.");
        const info=await bridge.check_update(!manual);
        badge.classList.remove("is-checking");
        badge.textContent="v"+(info.current||version);
        if(info.available){
          badge.classList.add("is-stale");
          badge.title="Dostępna wersja "+info.version+". Kliknij, aby zainstalować.";
          if(await showUpdatePrompt(info.current,info.version)){
            if([...tabs.values()].some(tab=>getStatus(tab).dirty||getStatus(tab).busy)){
              error("Zapisz wszystkie mapy i poczekaj na zakończenie operacji.");
              return;
            }
            installing=true;
            badge.textContent="pobieram…";
            const result=await bridge.install_update(info.version);
            if(!result?.started)throw Error(result?.reason||"Nie udało się przygotować aktualizacji.");
            staged=true;
            badge.textContent="zamknij GeoStudio";
            badge.title=result.reason;
            error(result.reason);
          }
        }else{
          badge.classList.remove("is-stale");
          badge.title=info.reason||("Wersja "+(info.current||version)+" jest aktualna.");
          if(manual&&info.reason)error(info.reason);
        }
      }catch(err){
        if(manual||installing)error("Aktualizacja: "+(err.message||err));
      }finally{
        checking=false;
        badge.classList.remove("is-checking");
        if(!staged)badge.textContent="v"+(version||"—");
      }
    };
    badge.addEventListener("click",()=>runCheck(true));
    // Wait until boot has created the document tabs and checked access.
    setTimeout(()=>runCheck(false),1500);
  }
    window.GeoStudioTabs={status,openConverted(id){append(id);select(id);},newMap:()=>newTab(true),openFileInNew:(file,style)=>newTab(false,file,style)};
  $("add-tab").addEventListener("click",()=>newTab());
  window.addEventListener("beforeunload",event=>{
    if([...tabs.values()].some(tab=>getStatus(tab).dirty)){
      event.preventDefault();event.returnValue="";
    }
  });
  async function syncAccess(){
    try{
      const data=await request("/auth/status");
      if(!data.enabled)return;
      accessActive=!!data.active;
      $("auth-account").hidden=false;
      $("auth-logout").disabled=!!data.loggedOut;
      $("auth-admin").hidden=!data.admin;
      $("auth-refresh").disabled=!data.canRefresh;
      window.GeoStudioAdmin?.syncAccess(data);
      $("auth-account-label").textContent=data.email||"Konto";
      $("auth-account-label").title=data.email||"Konto";
      $("auth-email").textContent=data.email||"Brak zalogowanego konta";
      $("auth-expiry").textContent=data.active
        ? (data.expiresAt?"Ważność do: "+new Date(data.expiresAt).toLocaleString("pl-PL"):"Dostęp bezterminowy")
        : "Dostęp nieaktywny";
      $("auth-devices").textContent=data.active
        ? ((data.deviceLimit?"Komputery: "+data.deviceCount+" / "+data.deviceLimit:"Komputery: bez limitu")
           +(data.deviceId?" · ID: "+data.deviceId:""))
        : "";
      $("app-version").disabled=!!data.updatesDisabled;
      $("auth-offline").textContent=data.offlineUnlimited
        ? (data.offline?"Tryb offline: bezterminowo":"Licencja offline: bezterminowo")
        : data.offlineUntil
          ? ((data.offline?"Tryb offline do: ":"Licencja offline do: ")+new Date(data.offlineUntil).toLocaleString("pl-PL"))
          : "Praca offline niedostępna";
      const notice=$("auth-notice");
      notice.hidden=accessActive&&!data.storageWarning&&!data.offline;
      $("auth-message").textContent=accessActive?(data.offline
        ? ("Tryb offline · "+(data.offlineUnlimited?"dostęp bezterminowy":"dostęp do "+new Date(data.offlineUntil).toLocaleString("pl-PL"))+". "+(data.storageWarning||""))
        : (data.storageWarning||"")):
        ((data.message||"Brak aktywnego dostępu.")+" Zapisz kopie otwartych map. Dalsza edycja jest zablokowana."
         +(data.storageWarning?" "+data.storageWarning:""));
      $("auth-save-copy").hidden=accessActive;
      updateControls();
    }catch(_){}
  }
  window.addEventListener("geostudio-admin-denied",event=>error(event.detail));
  $("auth-admin").addEventListener("click",()=>{
    $("auth-account").open=false;
    window.GeoStudioAdmin?.open();
  });
  $("auth-refresh").addEventListener("click",async()=>{
    $("auth-refresh").disabled=true;
    try{
      const data=await request("/auth/refresh",{method:"POST"});
      await syncAccess();
      if(data.refreshBusy)error("Sprawdzanie uprawnień jest już w toku.");
      else if(!data.active)error(data.message||"Nie udało się potwierdzić dostępu.");
      else if(data.offline)error("Nadal działasz w trybie offline.");
      else error("Uprawnienia są aktualne.");
    }catch(e){error(e.message);}
    finally{await syncAccess();}
  });
  $("auth-save-copy").addEventListener("click",async()=>{
    const tab=tabs.get(active);
    if(!tab||!getStatus(tab).loaded){error("Wybierz zakładkę z otwartą mapą.");return;}
    if(getStatus(tab).busy){error("Poczekaj na zakończenie trwającej operacji.");return;}
    const editor=tab.frame.contentWindow.GeoStudioDocument;
    if(!editor?.saveCopy){error("Edytor nie jest gotowy do zapisu.");return;}
    try{await editor.saveCopy();}catch(e){error(e.message);}
  });
  $("auth-change").addEventListener("click",async()=>{
    if(!window.confirm("Zmienić konto? Bieżące okno pozostanie otwarte do zapisania map. Nowe konto otworzy osobne okno."))return;
    $("auth-change").disabled=true;
    try{
      await request("/auth/logout",{method:"POST"});await syncAccess();
      const bridge=await waitForBridge(1500);
      if(!bridge?.change_account){
        error("Uruchom nowy proces GeoStudio z opcją --login.");
        return;
      }
      const result=await bridge.change_account();
      if(!result.started)throw Error(result.reason||"Nie udało się otworzyć logowania.");
      $("auth-account").open=false;
    }catch(e){error(e.message);}
    finally{$("auth-change").disabled=false;}
  });
  $("auth-logout").addEventListener("click",async()=>{
    if(!window.confirm("Wylogować? Zapisz otwarte mapy przed zamknięciem programu."))return;
    try{await request("/auth/logout",{method:"POST"});await syncAccess();}
    catch(e){error(e.message);}
  });
  async function boot(){
    try{
      const result=await request("/api/documents");
      limit=result.limit||10;
      ready=true;
      // Token jest już znany, więc /version odpowie.
      initVersionBadge();
      await syncAccess();
      setInterval(syncAccess,3000);
      for(const id of result.documents)append(id);
      if(tabs.size)select([...tabs.keys()][0]);else await newTab();
      updateControls();
    }catch(e){error(e.message);}
  }
  boot();
})();
