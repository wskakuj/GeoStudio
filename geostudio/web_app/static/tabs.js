/* Host keep-alive frames: each editor owns its camera, UI and scoped API. */
(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  const token=document.querySelector('meta[name="api-token"]').content;
  const tabs=new Map();
  let active=null, limit=10, creating=false, errorTimer=null, ready=false, accessActive=true;
  let startupUsed=false,compareBusy=false,startupRecoveryPrompt=false;
  const markStartupUsed=()=>{
    // Dismissing the startup recovery offer is not editing a map.
    if(startupRecoveryPrompt&&$("recovery-dialog")?.open)return;
    startupUsed=true;
  };
  for(const name of ["pointerdown","keydown","wheel"])window.addEventListener(name,markStartupUsed,{capture:true});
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
    $("compare-maps").disabled=!ready||!accessActive||compareBusy||
      [...tabs.values()].filter(tab=>tab.status.loaded).length<2;
  }
  function select(id){
    if(!tabs.has(id))return;
    if(sharePicking&&sharePicking.id!==id)sharePicking.editor.cancelShareArea();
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
    updateControls();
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
    tab.loaded=new Promise(resolve=>frame.addEventListener("load",()=>{
      // Pointer/key events inside an iframe do not bubble into the host.
      // Suppress a delayed startup offer if the user has begun working.
      try{
        for(const name of ["pointerdown","keydown","wheel"])
          frame.contentDocument.addEventListener(name,markStartupUsed,{capture:true});
      }catch(_){}
      resolve();
    },{once:true}));
    tabs.set(id,tab);
    frame.src="/document/"+encodeURIComponent(id);
    $("tab-list").append(node);$("editors").append(frame);
    updateControls();
    return tab;
  }
  async function newTab(openNative=false,file=null,style=null,recovery=null){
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
      if(recovery)await editor.restoreRecovery(recovery);
      else if(file)await editor.openFile(file,style);
      else if(openNative)await editor.openPicker();
      return true;
    }catch(e){error(e.message);return false;}
    finally{creating=false;updateControls();}
  }
  async function closeTab(id){
    const tab=tabs.get(id);if(!tab)return;
    if(sharePicking?.id===id)sharePicking.editor.cancelShareArea();
    const snapshot=getStatus(tab);
    if(snapshot.busy){
      // Zablokowana zakładka nie może być ślepą uliczką: po potwierdzeniu
      // zamykamy ją mimo to, bo inaczej użytkownik zostaje bez wyjścia.
      const forced=window.confirm(
        "Mapa zgłasza trwającą operację.\n\n"+
        "Spróbować zamknąć zakładkę? Program zabezpieczy zatwierdzone zmiany. Niezakończony szkic może przepaść.");
      if(!forced){error("Poczekaj na zakończenie operacji w tej mapie.");return;}
    }
    const dirty=!!snapshot.dirty;
    if(dirty&&!window.confirm("Mapa "+(snapshot.name||"")+" ma niezapisane zmiany. Zamknąć bez zapisywania do MAP, zachowując kopię awaryjną w aplikacji Windows?"))return;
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

  // Geometry comparison uses current local snapshots; never imports or edits.
  const compareDialog=$("compare-dialog");
  const cmpNum=(n,d=2)=>n==null?"—":Number(n).toLocaleString("pl-PL",{maximumFractionDigits:d});
  const cmpPct=n=>n==null?"—":cmpNum(100*n,1)+"%";
  const cmpStatus={matched:"Dopasowany",review:"Do sprawdzenia",missing:"Brak pokrycia"};
  function clearComparison(){
    $("compare-results").hidden=true;
    $("compare-status").textContent="";
    $("compare-rows").replaceChildren();
    $("compare-preview").replaceChildren();
  }
  function showComparePreview(row){
    const svg=$("compare-preview");
    svg.replaceChildren();
    const parts=row.preview;
    if(parts){
      const all=[...parts.reference,...parts.candidates.flat()].flat();
      if(all.length){
        const xs=all.map(p=>p[0]),ys=all.map(p=>p[1]);
        const xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(...ys),ymax=Math.max(...ys);
        const scale=Math.min(292/Math.max(.001,xmax-xmin),192/Math.max(.001,ymax-ymin));
        const X=x=>160+(x-(xmin+xmax)/2)*scale;
        const Y=y=>110+(y-(ymin+ymax)/2)*scale;
        for(const [rings,cls] of [[parts.reference,"ref"],...parts.candidates.map(rings=>[rings,"cand"])]){
          const path=document.createElementNS("http://www.w3.org/2000/svg","path");
          path.setAttribute("class","compare-outline "+cls);
          path.setAttribute("d",rings.map(r=>r.map((p,i)=>(i?"L":"M")+X(p[0]).toFixed(2)+" "+Y(p[1]).toFixed(2)).join(" ")+" Z").join(" "));
          path.setAttribute("fill-rule","evenodd");
          svg.append(path);
        }
      }
    }
    const a1={missing:"brak A1 w sprawdzanej",different:"inne A1",same:"zgodne A1",no_reference:"wzorzec bez A1"};
    $("compare-detail-text").textContent="ID wzorca: "+(row.referenceId||"—")+
      " · ID sprawdzanej: "+(row.candidateId||"—")+
      " · Powierzchnie: "+cmpNum(row.referenceArea)+" / "+cmpNum(row.candidateArea)+" m²"+
      " · Niepokryte: "+cmpNum(row.uncoveredArea)+" m²"+
      " · Punkty konturu: "+row.referenceVertices+" / "+(row.candidateVertices??"—")+
      " · Odległość granic (dyskretny Hausdorff): "+cmpNum(row.boundaryDistance,3)+" m"+
      (row.a1Status?" · "+a1[row.a1Status]:"")+
      (row.status==="review"?" · Brak jednoznacznego dopasowania; możliwy podział, scalenie lub przesunięcie. Obiekty przecinające wzorzec: "+row.overlapCount+" (podgląd maks. 8 największych przecięć).":"")+
      (!parts?" · Podgląd zbyt złożony; metryki pozostają dostępne.":"");
  }
  function renderComparison(report){
    const summary=$("compare-summary");
    summary.replaceChildren();
    const metrics=[
      ["Pokrycie wzorca",cmpPct(report.coverage)],
      ["Średnie IoU par",cmpPct(report.meanIoU)],
      ["Dopasowane",report.matched+" / "+report.reference.valid],
      ["Do sprawdzenia / brak",report.review+" / "+report.missing],
      ["Brak / inne A1",(report.a1.missing||0)+" / "+(report.a1.different||0)],
      ["Niepokryte pole",cmpNum(report.uncoveredArea)+" m²"],
    ];
    for(const [label,value] of metrics){
      const card=document.createElement("div"),name=document.createElement("small"),number=document.createElement("strong");
      name.textContent=label;number.textContent=value;card.append(name,number);summary.append(card);
    }
    const skipped=side=>Object.values(side.excluded).reduce((a,b)=>a+b,0);
    $("compare-notes").textContent=
      "Wzorzec: "+report.reference.name+" (rew. "+report.reference.revision+", poprawne "+report.reference.valid+"/"+report.reference.total+") · "+
      "Sprawdzana: "+report.candidate.name+" (rew. "+report.candidate.revision+", poprawne "+report.candidate.valid+"/"+report.candidate.total+"). "+
      "Poza wzorcem: "+report.candidateOutsideReference+" (bez oceny). "+
      (skipped(report.reference)+skipped(report.candidate)?"Pominięte otwarte, błędne lub zbyt złożone poligony: "+skipped(report.reference)+" / "+skipped(report.candidate)+". ":"")+
      (report.unknownCrs?"Niepotwierdzony układ współrzędnych — upewnij się, że obie mapy używają tego samego układu metrycznego. ":"")+
      (report.truncated?"Pokazano "+report.rows.length+" z "+report.totalRows+" wyników; liczniki dotyczą całości. ":"")+
      "Analiza dotyczy obrysów P, nie masek wizualnych. Podgląd może być uproszczony.";
    const body=$("compare-rows");body.replaceChildren();
    let first=null;
    for(const row of report.rows){
      const tr=document.createElement("tr"),button=document.createElement("button");
      button.type="button";button.textContent=row.referenceA1||"(brak A1)";
      button.title=row.referenceId||"Brak ID";
      const firstCell=document.createElement("td");firstCell.append(button);tr.append(firstCell);
      for(const value of [row.candidateA1??"—",cmpStatus[row.status],cmpPct(row.coverage),cmpPct(row.iou),cmpNum(row.areaDelta)]){
        const td=document.createElement("td");td.textContent=value||"(brak A1)";tr.append(td);
      }
      const choose=()=>{
        for(const selected of body.querySelectorAll("tr.selected"))selected.classList.remove("selected");
        tr.classList.add("selected");showComparePreview(row);
      };
      tr.addEventListener("click",choose);button.addEventListener("focus",choose);body.append(tr);
      if(!first)first=choose;
    }
    $("compare-results").hidden=false;
    if(first)first();
  }
  function openComparison(){
    if(!accessActive||compareBusy)return;
    const available=[...tabs.values()].filter(t=>getStatus(t).loaded);
    if(available.length<2){error("Otwórz dwie mapy w osobnych zakładkach.");return;}
    for(const id of ["compare-reference","compare-candidate"]){
      const select=$ (id);select.replaceChildren();
      for(const tab of available){
        const option=document.createElement("option");option.value=tab.id;option.textContent=getStatus(tab).name||"Mapa";
        select.append(option);
      }
    }
    $("compare-reference").selectedIndex=0;
    $("compare-candidate").selectedIndex=1;
    clearComparison();compareDialog.showModal();
  }
  $("compare-maps").addEventListener("click",openComparison);
  $("compare-close").addEventListener("click",()=>{if(!compareBusy)compareDialog.close();});
  compareDialog.addEventListener("cancel",event=>{if(compareBusy)event.preventDefault();});
  for(const id of ["compare-reference","compare-candidate","compare-code"]){
    $(id).addEventListener("change",clearComparison);
  }
  $("compare-run").addEventListener("click",async()=>{
    if(compareBusy||!accessActive)return;
    const reference=$("compare-reference").value,candidate=$("compare-candidate").value;
    if(reference===candidate){$("compare-status").textContent="Wybierz dwie różne mapy.";return;}
    const selected=[tabs.get(reference),tabs.get(candidate)];
    if(selected.some(t=>!t||getStatus(t).busy||getStatus(t).unfinished)){
      $("compare-status").textContent="Zakończ trwające operacje i szkice w obu zakładkach.";
      return;
    }
    clearComparison();compareBusy=true;updateControls();
    const controls=["compare-run","compare-close","compare-reference","compare-candidate","compare-code"];
    for(const id of controls)$(id).disabled=true;
    $("compare-status").textContent="Porównywanie geometrii…";
    try{
      const query=new URLSearchParams({reference,candidate,code:$("compare-code").value});
      const report=await request("/api/documents/compare?"+query);
      if(!accessActive)throw Error("Brak aktywnego dostępu.");
      renderComparison(report);$("compare-status").textContent="Porównanie zakończone. Kliknij wynik, aby zobaczyć obrysy.";
    }catch(e){$("compare-status").textContent=e.message||String(e);}
    finally{compareBusy=false;for(const id of controls)$(id).disabled=false;updateControls();}
  });

  // A real modal (top layer) blocks pointer and keyboard access to editor
  // iframes until the user declines, cancels, or finishes the update.
  const updateBusy=()=>creating||compareBusy||[...tabs.values()].some(tab=>{
    try{
      const editor=tab.frame.contentWindow.GeoStudioDocument;
      if(!editor)return true;
      const snapshot=editor.status();
      return !!(snapshot.dirty||snapshot.busy||snapshot.unfinished);
    }catch(_){return true;}
  })||!!$("admin-dialog").open||$("compare-dialog").open;
  const updateSize=n=>(Math.max(0,Number(n)||0)/1048576).toLocaleString("pl-PL",{
    minimumFractionDigits:1,maximumFractionDigits:1})+" MB";
  const updateDelay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  function updateNotice(message){
    $("update-notice").textContent=message;
    $("update-notice").hidden=!message;
  }
  function showUpdateStage(progress){
    const phase=progress?.phase;
    const total=Math.max(0,Number(progress?.total)||0);
    const received=Math.max(0,Math.min(total,Number(progress?.received)||0));
    const verified=phase==="ready"||phase==="closing";
    const percent=total?Math.min(verified?100:99,Math.floor(received*100/total)):0;
    const phaseText=({
      checking:"Sprawdzanie podpisu i łączenie z GitHub…",
      downloading:"Pobieranie aktualizacji…",
      verifying:"Weryfikacja pobranego instalatora…",
      ready:"Aktualizacja pobrana i zweryfikowana",
      closing:"Zamykanie GeoStudio i uruchamianie instalatora…"
    })[phase]||"Przygotowywanie aktualizacji…";
    if($("update-phase").textContent!==phaseText)$("update-phase").textContent=phaseText;
    $("update-percent").textContent=total?percent+"%":"—";
    const bar=$("update-progress");
    if(total)bar.value=percent;
    else bar.removeAttribute("value");
    $("update-bytes").textContent=total?updateSize(received)+" z "+updateSize(total):"Oczekiwanie na połączenie";
    $("update-size").textContent=verified?"Sprawdzono podpis i SHA-256":"";
  }
  function askUpdateChoice(dialog){
    return new Promise(resolve=>{
      const later=$("update-later"),install=$("update-install");
      const finish=accepted=>{
        later.onclick=null;install.onclick=null;dialog.oncancel=null;
        resolve(accepted);
      };
      later.onclick=()=>finish(false);
      install.onclick=()=>finish(true);
      dialog.oncancel=event=>{event.preventDefault();finish(false);};
    });
  }
  function dismissUpdate(dialog,message){
    updateNotice(message);
    const later=$("update-later");
    $("update-install").hidden=true;
    later.textContent="Zamknij";
    later.disabled=false;
    later.focus();
    return new Promise(resolve=>{
      const done=()=>{
        later.onclick=null;dialog.oncancel=null;
        dialog.close();resolve();
      };
      later.onclick=done;
      dialog.oncancel=event=>{event.preventDefault();done();};
    });
  }
  async function showUpdatePrompt(bridge,info){
    const dialog=$("update-dialog"),later=$("update-later"),install=$("update-install");
    $("update-title").textContent="Dostępna nowa wersja";
    $("update-from").textContent="v"+info.current;
    $("update-to").textContent="v"+info.version;
    $("update-description").textContent=
      "Program pobierze "+(info.size?updateSize(info.size)+" danych, ":"")+
      "zweryfikuje instalator, zamknie się, zainstaluje nową wersję i uruchomi ponownie.";
    $("update-progress-area").hidden=true;
    updateNotice("");
    later.textContent="Nie teraz";later.disabled=false;install.hidden=false;install.disabled=false;
    dialog.showModal();
    install.focus();
    if(!await askUpdateChoice(dialog)){dialog.close();return;}
    if(updateBusy()){
      await dismissUpdate(dialog,"Zapisz wszystkie mapy, zakończ otwarte operacje i ponownie kliknij numer wersji.");
      return;
    }
    $("update-title").textContent="Pobieranie aktualizacji";
    $("update-description").textContent="GeoStudio pozostanie otwarte do pobrania i sprawdzenia całego instalatora. Nie musisz zamykać go ręcznie.";
    $("update-progress-area").hidden=false;
    install.hidden=true;later.textContent="Anuluj pobieranie";
    showUpdateStage({phase:"checking",received:0,total:info.size});
    let pending=true,cancelling=false,polling=null;
    const requestCancel=async()=>{
      if(!pending||cancelling)return;
      cancelling=true;
      later.disabled=true;
      updateNotice("Anulowanie pobierania…");
      try{
        const result=await bridge.cancel_update();
        if(!result?.cancelled){cancelling=false;later.disabled=false;updateNotice("");}
      }catch(_){cancelling=false;later.disabled=false;updateNotice("Nie udało się anulować. Spróbuj ponownie.");}
    };
    later.onclick=requestCancel;
    dialog.oncancel=event=>{event.preventDefault();requestCancel();};
    const poll=async()=>{
      if(!pending)return;
      try{
        const data=await bridge.update_progress();
        if(pending&&data?.phase!=="idle"){
          showUpdateStage(data);
        }
      }catch(_){}
      if(pending)polling=setTimeout(poll,200);
    };
    try{
      const task=bridge.install_update(info.version);
      polling=setTimeout(poll,120);
      const result=await task;
      pending=false;clearTimeout(polling);
      later.onclick=null;dialog.oncancel=event=>event.preventDefault();
      if(!result?.started){
        await dismissUpdate(dialog,result?.reason||"Nie udało się przygotować aktualizacji.");
        return;
      }
      if(cancelling){
        await bridge.cancel_update();
        await dismissUpdate(dialog,"Anulowano aktualizację.");
        return;
      }
      later.disabled=true;
      updateNotice("");
      $("update-title").textContent="Aktualizacja gotowa";
      showUpdateStage({phase:"ready",received:info.size,total:info.size});
      await updateDelay(400);
      // The modal keeps the editor inert, but check again for a prior
      // in-flight UI operation before authorizing normal native closure.
      if(updateBusy()){
        await bridge.cancel_update();
        await dismissUpdate(dialog,"Zakończ operacje i ponownie sprawdź aktualizację.");
        return;
      }
      $("update-title").textContent="Instalowanie aktualizacji";
      showUpdateStage({phase:"closing",received:info.size,total:info.size});
      const closing=await bridge.finish_update(info.version);
      if(!closing?.closing){
        await bridge.cancel_update();
        await dismissUpdate(dialog,closing?.reason||"Nie udało się zamknąć programu.");
      }
    }catch(err){
      pending=false;clearTimeout(polling);
      try{await bridge.cancel_update();}catch(_){}
      await dismissUpdate(dialog,"Aktualizacja: "+(err.message||err));
    }finally{
      pending=false;clearTimeout(polling);
    }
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
  const recoveryDialog=$("recovery-dialog");
  let recoveryRecords=[],recoveryRestoring=false;
  async function refreshRecovery(automatic=false){
    const bridge=await waitForBridge();
    if(!bridge?.list_recoveries||!accessActive)return false;
    recoveryRecords=await bridge.list_recoveries(automatic);
    $("recover-maps").hidden=false;
    const list=$("recovery-list");list.replaceChildren();
    for(const entry of recoveryRecords){
      const option=document.createElement("option");
      option.value=entry.key;
      const date=new Date(entry.savedAt);
      option.textContent=entry.name+" — "+(Number.isNaN(date.getTime())?entry.savedAt:date.toLocaleString("pl-PL"))+" (wersja "+entry.revision+")"+(entry.skipped?" · pominięta":"");
      list.append(option);
    }
    if(recoveryRecords.length)list.selectedIndex=0;
    $("recovery-restore").disabled=!recoveryRecords.length;
    return !!recoveryRecords.length;
  }
  async function openRecoveryDialog(){
    try{
      if(await refreshRecovery()){
        $("recovery-status").textContent="";
        if(!recoveryDialog.open)recoveryDialog.showModal();
        return true;
      }
    }catch(e){error("Kopie awaryjne: "+e.message);}
    return false;
  }
  $("recover-maps").addEventListener("click",async()=>{
    if(!await openRecoveryDialog())error("Brak dostępnych lokalnych kopii awaryjnych.");
  });
  async function skipRecovery(){
    if(recoveryRestoring)return;
    const displayed=recoveryRecords.map(({key,generation})=>({key,generation}));
    recoveryRestoring=true;
    $("recovery-later").disabled=true;$("recovery-restore").disabled=true;
    $("recovery-status").textContent="Zapamiętywanie pominiętych kopii…";
    try{
      const bridge=await waitForBridge();
      if(!bridge?.skip_recoveries)throw Error("Nie można zapamiętać pominiętych kopii.");
      await bridge.skip_recoveries(displayed);
      recoveryDialog.close();
    }catch(e){
      $("recovery-status").textContent="Nie zapisano pominięcia: "+e.message;
    }finally{
      recoveryRestoring=false;
      $("recovery-later").disabled=false;
      $("recovery-restore").disabled=!recoveryRecords.length;
    }
  }
  $("recovery-later").addEventListener("click",skipRecovery);
  recoveryDialog.addEventListener("cancel",ev=>{
    ev.preventDefault();if(!recoveryRestoring)void skipRecovery();
  });
  $("recovery-restore").addEventListener("click",async()=>{
    if(recoveryRestoring)return;
    const record=recoveryRecords.find(r=>r.key===$("recovery-list").value);
    if(!record)return;
    recoveryRestoring=true;
    $("recovery-restore").disabled=true;$("recovery-later").disabled=true;
    $("recovery-status").textContent="Odzyskiwanie mapy…";
    try{
      const tab=[...tabs.values()].find(t=>!getStatus(t).loaded&&!getStatus(t).busy);
      if(tab){
        select(tab.id);await tab.loaded;
        await tab.frame.contentWindow.GeoStudioDocument.restoreRecovery(record);
      }else if(!await newTab(false,null,null,record))throw Error("Nie udało się odzyskać mapy w nowej zakładce.");
      recoveryDialog.close();
      await refreshRecovery();
    }catch(e){$("recovery-status").textContent=e.message;}
    finally{
      recoveryRestoring=false;
      $("recovery-later").disabled=false;
      $("recovery-restore").disabled=!recoveryRecords.length;
    }
  });
  async function initVersionBadge(){
    const badge=$("app-version");
    if(!badge)return;
    let version="";
    try{
      const data=await request("/version");
      version=data.version||"";
    }catch(_){}
    badge.textContent="v"+(version||"—");
    badge.title="Wersja "+version+". Kliknij, aby sprawdzić aktualizacje.";
    let checking=false;
    const runCheck=async(manual)=>{
      if(checking||badge.disabled)return;
      checking=true;
      badge.classList.add("is-checking");
      if(manual)badge.textContent="sprawdzam…";
      try{
        const bridge=await waitForBridge();
        if(!bridge?.check_update)throw Error("Mostek aplikacji nie jest gotowy. Spróbuj ponownie za chwilę.");
        const info=await bridge.check_update(!manual);
        badge.classList.remove("is-checking");
        badge.textContent="v"+(info.current||version);
        if(info.available){
          badge.classList.add("is-stale");
          badge.title="Dostępna wersja "+info.version+". Kliknij, aby zainstalować.";
          // Only the single startup check may prompt automatically. If it
          // completes after the user starts working, keep just the badge.
          if(manual||(!startupUsed&&!updateBusy())){
            await showUpdatePrompt(bridge,info);
          }
        }else{
          badge.classList.remove("is-stale");
          badge.title=info.reason||("Wersja "+(info.current||version)+" jest aktualna.");
          if(manual)error(info.reason||("Masz aktualną wersję "+(info.current||version)+"."));
        }
      }catch(err){
        if(manual)error("Aktualizacja: "+(err.message||err));
      }finally{
        checking=false;
        badge.classList.remove("is-checking");
        badge.textContent="v"+(version||"—");
      }
    };
    badge.addEventListener("click",()=>runCheck(true));
    // Exactly one automatic release check per application start, after
    // authentication and the initial editor have initialized. No interval.
    await Promise.all([...tabs.values()].map(tab=>tab.loaded));
    await runCheck(false);
  }
  window.GeoStudioTabs={status,openConverted(id){append(id);select(id);},newMap:()=>newTab(true),openFileInNew:(file,style)=>newTab(false,file,style),
    shortcutsChanged(bindings){
      for(const tab of tabs.values()){
        try{tab.frame.contentWindow.GeoStudioDocument?.setShortcuts?.(bindings);}catch(_error){}
      }
    }};

  $("add-tab").addEventListener("click",()=>newTab());
  window.addEventListener("beforeunload",event=>{
    if(!window.pywebview?.api?.document_call&&[...tabs.values()].some(tab=>getStatus(tab).dirty)){
      event.preventDefault();event.returnValue="";
    }
  });
  async function syncAccess(){
    try{
      const data=await request("/auth/status");
      if(!data.enabled)return;
      const nextShareAccount=data.active?data.email:null;
      if(nextShareAccount!==syncAccess.shareAccount){
        for(const tab of tabs.values())tab.frame.contentWindow.GeoStudioDocument?.clearSharedNote?.();
        syncAccess.shareAccount=nextShareAccount;
      }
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
  // GeoStudio Share is a separate, optional service. Desktop never exposes
  // Firebase credentials to JS: the local FastAPI endpoint proxies requests.
  const shareDialog=$("share-dialog");
  let shareOrigin="",shareBusy=false,shareReady=false,shareCrop=null,sharePicking=null;
  const shareBytes=n=>(Number(n||0)/1024/1024).toLocaleString("pl-PL",{maximumFractionDigits:2})+" MB";
  const shareDate=n=>n?new Date(n).toLocaleString("pl-PL"):"Bezterminowo";
  const shareLink=id=>shareOrigin+"/s/"+encodeURIComponent(id);
  const supportedShareCRS=new Set([2180,2176,2177,2178,2179]);
  let shareOrthoScope="";
  function shareEpsg(id){
    const tab=tabs.get(id);
    const value=Number(tab?getStatus(tab).mapEPSG:null);
    return supportedShareCRS.has(value)?value:null;
  }
  function syncShareOrtho(id){
    const control=$("share-orthophoto"),epsg=shareEpsg(id);
    const scope=id+":"+(epsg??"");
    if(shareOrthoScope!==scope||!epsg)control.checked=false;
    shareOrthoScope=scope;
    control.disabled=!epsg||shareBusy;
    $("share-orthophoto-help").textContent=epsg
      ?"EPSG:"+epsg+". Odbiorca może ręcznie włączyć zdjęcia GUGiK. Dopiero wtedy jego przeglądarka wysyła do Geoportalu współrzędne widocznego fragmentu mapy."
      :"Najpierw potwierdź układ tej mapy w Podkłady → Układy EPSG. Dla tej opcji obsługiwane są układy PL-1992 i PL-2000.";
  }
  function shareOptions(){
    const tab=$("share-source").value;
    if(!tab)throw Error("Wybierz otwartą mapę.");
    const useCrop=$("share-scope").value==="crop";
    if(useCrop&&shareCrop?.id!==tab)throw Error("Najpierw zaznacz prostokąt na mapie.");
    const epsg=shareEpsg(tab);
    const orthoEpsg=$("share-orthophoto").checked&&shareOrthoScope===tab+":"+epsg?epsg:null;
    return {documentId:tab,...(useCrop?{crop:shareCrop.value}:{}),...(orthoEpsg?{orthoEpsg}:{}),
      includeAttributes:$("share-attributes").checked,
      attributeEncoding:$("share-attribute-encoding").value,
      includeInventory:$("share-inventory").checked,includeOwnership:$("share-ownership").checked,
      allowNotes:!$("share-notes").disabled&&$("share-notes").checked,
      protectShare:!$("share-protect").disabled&&$("share-protect").checked,days:Number($("share-days").value)};
  }
  function shareFeedback(message,invalid=false){
    $("share-feedback").textContent=message;
    $("share-feedback").classList.toggle("share-error",invalid);
  }
  function shareSources(){
    const select=$("share-source"),chosen=select.value||active;
    select.replaceChildren();
    for(const [id,tab] of tabs){
      if(!getStatus(tab).loaded)continue;
      const option=document.createElement("option");option.value=id;
      option.textContent=getStatus(tab).name||"Mapa";select.append(option);
    }
    if([...select.options].some(o=>o.value===chosen))select.value=chosen;
    syncShareOrtho(select.value);
    const cropMode=$("share-scope").value==="crop";
    const crop=shareCrop?.id===select.value?shareCrop.value:null;
    const unavailable=!select.value||shareBusy||(cropMode&&!crop);
    $("share-crop-controls").hidden=!cropMode;
    $("share-choose-crop").disabled=!select.value||shareBusy;
    $("share-choose-crop").textContent=crop?"Zmień prostokąt":"Zaznacz prostokąt na mapie";
    $("share-crop-status").textContent=crop?(
      "Wybrany wycinek: "+((crop.bounds[2]-crop.bounds[0]).toLocaleString("pl-PL",{maximumFractionDigits:1}))+" × "+
      ((crop.bounds[3]-crop.bounds[1]).toLocaleString("pl-PL",{maximumFractionDigits:1}))+" m."
    ):"Narysuj prostokąt. Bez zaznaczenia nie można udostępnić wycinka.";
    $("share-preview").disabled=unavailable;
    $("share-export").disabled=unavailable;
    $("share-publish").disabled=unavailable||!shareReady;
  }
  async function chooseShareCrop(){
    if(shareBusy||sharePicking)return;
    const id=$("share-source").value,tab=tabs.get(id);
    const editor=tab?.frame.contentWindow.GeoStudioDocument;
    if(!editor?.chooseShareArea)return;
    const previous=shareCrop?.id===id?shareCrop.value.bounds:null;
    select(id);
    sharePicking={id,editor};
    $("share-open").disabled=true;
    shareDialog.close();
    try{
      tab.frame.contentWindow.focus();
      const value=await editor.chooseShareArea(previous);
      if(value&&tabs.get(id)===tab&&active===id)shareCrop={id,value};
      shareFeedback(value?"Zaznaczono wycinek. Sprawdź podgląd odbiorcy.":"Anulowano zaznaczenie.");
    }catch(e){shareFeedback(e.message,true);}
    finally{
      sharePicking=null;
      $("share-open").disabled=false;
      shareSources();
      if(!shareDialog.open)shareDialog.showModal();
      $("share-choose-crop").focus();
    }
  }
  const inbox=$("share-inbox");
  const inboxBadge=$("share-inbox-badge");
  const replyOptions=value=>({method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(value)});
  const shareThreadPath=(shareId,noteId)=>"/api/share/"+encodeURIComponent(shareId)+"/notes/"+encodeURIComponent(noteId);
  let inboxBusy=false, inboxEpoch=0, listEpoch=0, inboxCursor=null, loadingMore=false;
  let inboxSelected=null;
  function setNoteStatus(badge,reviewed){
    badge.dataset.status=reviewed?"reviewed":"pending";
    const icon=document.createElement("span");
    icon.setAttribute("aria-hidden","true");
    icon.textContent=reviewed?"✓":"●";
    badge.replaceChildren(icon,document.createTextNode(reviewed?"Rozpatrzona":"Do rozpatrzenia"));
  }
  function markInboxSelection(key){
    inboxSelected=key;
    for(const button of $("share-inbox-list").querySelectorAll(".share-inbox-row")){
      if(button.dataset.noteKey===key)button.setAttribute("aria-current","true");
      else button.removeAttribute("aria-current");
    }
  }
  async function refreshInbox(showErrors=false){
    if(inboxBusy||!ready||!accessActive)return;
    const list=$("share-inbox-list");
    const epoch=++inboxEpoch;
    inboxBusy=true;
    try{
      const data=await request("/api/share/notifications");
      if(epoch!==inboxEpoch)return;
      const count=Number(data.unread)||0;
      inboxBadge.textContent=count>0?" ("+count+")":"";
    }catch(_){
      if(epoch===inboxEpoch)inboxBadge.textContent="";
    }finally{inboxBusy=false;}
  }
  async function loadInbox(append=false){
    if(!inbox.open||!accessActive||append&&(!inboxCursor||loadingMore))return;
    const list=$("share-inbox-list"),more=$("share-inbox-more");
    const epoch=append?listEpoch:++listEpoch;
    const params=new URLSearchParams({filter:$("share-inbox-filter").value});
    if(append){params.set("cursor",inboxCursor);loadingMore=true;}
    else {
      inboxCursor=null;more.hidden=true;
      list.textContent="Wczytywanie uwag…";
    }
    more.disabled=true;
    try{
      const data=await request("/api/share/inbox?"+params.toString());
      if(listEpoch!==epoch||!inbox.open)return;
      if(!append)list.replaceChildren();
      if(!append&&!data.items?.length)list.textContent="Brak uwag pasujących do filtra.";
      for(const row of data.items||[]){
        const button=document.createElement("button"),title=document.createElement("strong");
        const meta=document.createElement("small"),preview=document.createElement("span");
        const badges=document.createElement("span"),status=document.createElement("span");
        const noteKey=shareThreadPath(row.shareId,row.noteId);
        button.type="button";button.className="share-inbox-row";
        button.dataset.noteKey=noteKey;
        button.dataset.status=row.reviewed?"reviewed":"pending";
        if(inboxSelected===noteKey)button.setAttribute("aria-current","true");
        badges.className="share-inbox-badges";
        status.className="share-review-state";
        setNoteStatus(status,row.reviewed===true);
        badges.append(status);
        if(row.unread){
          const unread=document.createElement("span");
          unread.className="share-note-unread";
          unread.textContent="Nieprzeczytana";
          badges.append(unread);
        }
        title.className="share-inbox-map";title.textContent=row.mapName;
        preview.className="share-inbox-preview";preview.textContent=row.preview;
        meta.textContent=row.author+" · "+shareDate(row.createdAt);
        button.append(badges,title,preview,meta);
        button.addEventListener("click",()=>{
          markInboxSelection(noteKey);
          void showShareThread($("share-inbox-thread"),row.shareId,row.noteId);
        });
        list.append(button);
      }
      inboxCursor=data.next||null;more.hidden=!inboxCursor;
    }catch(e){
      if(listEpoch===epoch&&inbox.open)list.textContent=e.message;
    }finally{
      if(append)loadingMore=false;
      if(listEpoch===epoch)more.disabled=false;
    }
  }
  $("share-inbox-open").addEventListener("click",()=>{
    if(!accessActive)return;
    const target=$("share-inbox-thread");
    target.hidden=true;target._shareThread=null;
    inbox.showModal();void loadInbox();void refreshInbox();
  });
  inbox.addEventListener("close",()=>{listEpoch++;inboxSelected=null;$("share-inbox-thread")._shareThread=null;});
  $("share-inbox-close").addEventListener("click",()=>inbox.close());
  $("share-inbox-refresh").addEventListener("click",()=>{void loadInbox();void refreshInbox();});
  $("share-inbox-filter").addEventListener("change",()=>loadInbox());
  $("share-inbox-more").addEventListener("click",()=>loadInbox(true));
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)void refreshInbox();});

  async function showShareThread(target,shareId,noteId){
    target.hidden=false;
    const key=Symbol("thread");
    target._shareThread=key;
    target.textContent="Wczytywanie wątku…";
    const path=shareThreadPath(shareId,noteId);
    try{
      const data=await request(path);
      if(target._shareThread!==key)return;
      target.replaceChildren();
      const heading=document.createElement("h3");
      heading.textContent="Wątek uwagi";target.append(heading);
      const appendMessage=(label,date,text)=>{
        const entry=document.createElement("article"),hd=document.createElement("strong"),body=document.createElement("p");
        hd.textContent=label+" · "+shareDate(date);body.textContent=text;
        entry.append(hd,body);target.append(entry);
      };
      appendMessage(data.note.author+" (podpis odbiorcy)",data.note.createdAt,data.note.text);
      for(const r of data.replies||[])appendMessage(r.role==="owner"?"Właściciel mapy":"Odbiorca",r.createdAt,r.text);
      const locate=document.createElement("button"), message=document.createElement("p");
      locate.type="button";locate.textContent="Pokaż miejsce uwagi";
      locate.addEventListener("click",async()=>{
        locate.disabled=true;
        try{
          const ids=[active,...tabs.keys()].filter(Boolean).slice(0,10);
          const place=await request(path+"/locate?documents="+encodeURIComponent(ids.join(",")));
          if(target._shareThread!==key)return;
          const tab=tabs.get(place.editor?.documentId);
          const geometry=place.anchor?.kind==="features"
            ?(place.anchor.items||[]).slice(0,20).map(item=>place.snapshot?.features?.[item.index]).filter(Boolean)
                .map(({closed,geometry})=>({closed,geometry})):null;
          const marker=place.anchor?.kind==="pin"?{point:place.anchor.point}:{features:geometry};
          const note={text:data.note.text,author:data.note.author,date:shareDate(data.note.createdAt),
            status:review.dataset.reviewed==="true"?"Rozpatrzona":"Do rozpatrzenia"};
          if(tab?.frame.contentWindow.GeoStudioDocument?.focusSharedNote(place.editor,marker,note)){
            if(inbox.open)inbox.close();
            if(shareDialog.open)shareDialog.close();
            select(place.editor.documentId);
          }else await showPublishedMap(place.snapshot,place.anchor,note);
        }catch(e){message.textContent=e.message;}
        finally{locate.disabled=false;}
      });
      const review=document.createElement("button"), reviewState=document.createElement("span");
      review.type="button";reviewState.className="share-review-state";
      reviewState.setAttribute("role","status");
      const setReview=reviewed=>{
        setNoteStatus(reviewState,reviewed);
        review.textContent=reviewed?"Oznacz do rozpatrzenia":"Oznacz jako rozpatrzoną";
        review.dataset.reviewed=String(reviewed);
      };
      setReview(data.reviewed===true);
      review.addEventListener("click",async()=>{
        if(review.disabled)return;
        review.disabled=true;
        try{
          const result=await request(path+"/review",replyOptions({reviewed:review.dataset.reviewed!=="true"}));
          if(target._shareThread!==key)return;
          setReview(result.reviewed===true);message.textContent="";
          if(inbox.open)void loadInbox();
        }catch(e){if(target._shareThread===key)message.textContent=e.message;}
        finally{review.disabled=false;}
      });
      const toolbar=document.createElement("div");toolbar.className="share-row-actions";
      toolbar.append(reviewState,locate,review);target.append(toolbar);
      if(data.canReply){
        const label=document.createElement("label"), input=document.createElement("textarea"), send=document.createElement("button");
        label.textContent="Odpowiedź dla odbiorcy";input.maxLength=1500;input.rows=3;
        label.append(input);send.type="button";send.textContent="Wyślij odpowiedź";
        send.addEventListener("click",async()=>{
          if(!input.value.trim())return;
          send.disabled=true;
          try{
            await request(path,replyOptions({text:input.value}));
            if(target._shareThread===key)await showShareThread(target,shareId,noteId);
          }catch(e){message.textContent=e.message;}
          finally{send.disabled=false;}
        });
        target.append(label,send);
      }else message.textContent="Ten wątek jest tylko do odczytu.";
      message.setAttribute("role","status");target.append(message);
      try{
        await request(path+"/seen",replyOptions({guestSeq:data.guestSeq}));
        void refreshInbox();
        if(inbox.open)void loadInbox();
      }catch(e){if(target._shareThread===key)message.textContent=e.message;}
    }catch(e){if(target._shareThread===key)target.textContent=e.message;}
  }

  async function showPublishedMap(snapshot,anchor,note){
    const frame=$("share-viewer-frame"), dialog=$("share-viewer-dialog");
    if(dialog.open)throw Error("Zamknij poprzedni podgląd mapy.");
    const loaded=new Promise(resolve=>frame.addEventListener("load",resolve,{once:true}));
    frame.src="/viewer.html";dialog.showModal();
    await loaded;
    frame.contentWindow.postMessage({type:"geostudio-local-share-preview",snapshot,anchor,note},"*");
  }

  function showAccessCode(code){
    if(!/^[a-f0-9]{32}$/.test(code||""))return false;
    $("share-access-result").hidden=false;
    $("share-access-code").value=code;
    $("share-access-code").focus();$("share-access-code").select();
    return true;
  }
  $("share-copy-access").addEventListener("click",async()=>{
    const field=$("share-access-code");
    try{await navigator.clipboard.writeText(field.value);shareFeedback("Kod skopiowany. Przekaż go odbiorcy osobno.");}
    catch(_){field.focus();field.select();shareFeedback("Skopiuj zaznaczony kod skrótem Ctrl+C.");}
  });
  const csvCell=value=>{
    let text=String(value??"");
    // Prevent Excel from interpreting exported comment text as a formula.
    if(/^[\s\u0000-\u0020\uFEFF]*[=+\-@＝＋－＠]/.test(text))text="'"+text;
    return '"'+text.replace(/"/g,'""')+'"';
  };
  async function downloadShareArchive(row,format){
    let after=0,data=null,archive=null;
    const url="/api/share/"+encodeURIComponent(row.id)+"/archive";
    for(let n=0;n<31;n++){
      data=await request(url+(after?"?after="+after+"&until="+archive.asOf:""));
      if(!archive){
        if(!Array.isArray(data.notes)||!Number.isSafeInteger(data.asOf))
          throw Error("Serwer zwrócił nieprawidłowe archiwum.");
        archive={format:"geostudio-share-archive-v1",asOf:data.asOf,share:data.share,notes:data.notes,replies:[]};
      }
      if(data.asOf!==archive.asOf||data.share?.id!==row.id||!Array.isArray(data.replies))
        throw Error("Publikacja zmieniła się podczas eksportu.");
      archive.replies.push(...data.replies);
      if(data.next===null)break;
      if(!Number.isSafeInteger(data.next)||data.next<=after)throw Error("Nieprawidłowy fragment archiwum.");
      after=data.next;
    }
    if(!archive||data?.next!==null)throw Error("Eksport nie został ukończony. Spróbuj ponownie.");
    let output=JSON.stringify(archive,null,2),mime="application/json;charset=utf-8";
    if(format==="csv"){
      const rows=[["Mapa","Identyfikator uwagi","Rodzaj","Podpis","Data UTC","Treść","Miejsce"]];
      const labels=new Map();
      for(const note of archive.notes){
        labels.set(note.id,note.author);
        const place=note.anchor?.kind==="pin"?"Pinezka: "+note.anchor.point?.join(", "):
          (note.anchor?.items||[]).map(x=>x.code+" "+(x.label||("obiekt "+(x.index+1)))).join("; ");
        rows.push([archive.share.name,note.id,"Uwaga",note.author,new Date(note.createdAt).toISOString(),note.text,place]);
      }
      for(const r of archive.replies)
        rows.push([archive.share.name,r.noteId,"Odpowiedź",r.role==="owner"?"Właściciel":labels.get(r.noteId)||"Odbiorca",
          new Date(r.createdAt).toISOString(),r.text,""]);
      output="\uFEFF"+rows.map(line=>line.map(csvCell).join(";")).join("\r\n");
      mime="text/csv;charset=utf-8";
    }
    const blob=new Blob([output],{type:mime}),object=URL.createObjectURL(blob),link=document.createElement("a");
    link.href=object;link.download="GeoStudio-uwagi-"+row.id+"."+format;
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(object),1500);
  }
  function shareListMessage(list,title,detail){
    const card=document.createElement("div");card.className="share-empty";
    const mark=document.createElement("span");mark.className="share-empty-mark";
    mark.textContent="◇";mark.setAttribute("aria-hidden","true");
    const heading=document.createElement("strong");heading.textContent=title;
    const hint=document.createElement("p");hint.className="share-muted";hint.textContent=detail;
    card.append(mark,heading,hint);list.replaceChildren(card);
  }
  function shareRenameForm(row,trigger){
    const form=document.createElement("form");form.className="share-rename";form.hidden=true;
    const label=document.createElement("label");label.textContent="Nazwa udostępnienia";
    const input=document.createElement("input");input.type="text";input.maxLength=100;input.required=true;
    const current=String(row.name||"Mapa").slice(0,100);
    label.append(input);
    const actions=document.createElement("div");actions.className="share-rename-actions";
    const save=document.createElement("button");save.type="submit";save.className="primary";save.textContent="Zapisz nazwę";
    const cancel=document.createElement("button");cancel.type="button";cancel.textContent="Anuluj";
    const feedback=document.createElement("p");feedback.className="share-muted";feedback.setAttribute("role","status");
    actions.append(save,cancel);form.append(label,actions,feedback);
    trigger.setAttribute("aria-expanded","false");
    form.id="share-rename-"+row.id;trigger.setAttribute("aria-controls",form.id);
    function close(){
      form.hidden=true;trigger.setAttribute("aria-expanded","false");trigger.focus({preventScroll:true});
    }
    trigger.addEventListener("click",()=>{
      if(!form.hidden){if(!save.disabled)close();return;}
      form.hidden=false;trigger.setAttribute("aria-expanded","true");
      input.value=current;feedback.textContent="";input.focus();input.select();
    });
    cancel.addEventListener("click",close);
    form.addEventListener("keydown",event=>{
      if(event.key==="Escape"){event.preventDefault();event.stopPropagation();if(!save.disabled)close();}
    });
    form.addEventListener("submit",async event=>{
      event.preventDefault();
      if(save.disabled)return;
      const name=input.value.trim();
      if(!name){feedback.textContent="Wpisz nazwę udostępnienia.";input.focus();return;}
      if(name===current){close();return;}
      save.disabled=true;cancel.disabled=true;input.readOnly=true;
      try{
        await request("/api/share/"+encodeURIComponent(row.id),{method:"PATCH",
          headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"rename",name})});
        shareFeedback("Zmieniono nazwę. Link do mapy pozostaje ten sam.");
        await shareList(row.id);
      }catch(e){feedback.textContent=e.message;input.focus();}
      finally{save.disabled=false;cancel.disabled=false;input.readOnly=false;}
    });
    return form;
  }
  async function shareList(focusId){
    const list=$("share-list");
    shareListMessage(list,"Wczytywanie udostępnień…","");
    $("share-notes").disabled=true;
    $("share-protect").disabled=true;
    if(!shareReady){
      shareListMessage(list,"Brak połączenia z GeoStudio Share","Zaloguj się online i sprawdź konfigurację udostępniania.");
      return;
    }
    try{
      const data=await request("/api/share");
      $("share-notes").disabled=data.notesSupported!==true;
      if($("share-notes").disabled)$("share-notes").checked=false;
      $("share-protect").disabled=data.codesSupported!==true;
      if($("share-protect").disabled)$("share-protect").checked=false;
      const used=data.usage?.usedBytes||0,quota=data.usage?.quotaBytes||1;
      $("share-usage").textContent=shareBytes(used)+" / "+shareBytes(quota);
      $("share-space").value=Math.min(100,100*used/quota);
      $("share-count").textContent=(data.usage?.activeCount||0)+" / "+(data.usage?.maxActive||20)+
        " aktywnych linków. Usunięcie publikacji zwalnia zajęte miejsce.";
      if(!Array.isArray(data.shares)||!data.shares.length){
        shareListMessage(list,"Nie masz jeszcze udostępnionych map","Nowe linki pojawią się w tym miejscu po publikacji.");return;
      }
      list.replaceChildren();
      const filter=$("share-filter").value;
      for(const row of data.shares){
        if(!/^[A-Za-z0-9_-]{20,64}$/.test(row.id))continue;
        const expired=row.expiresAt&&Number(row.expiresAt)<=Date.now();
        const current=expired?"expired":row.status;
        if(filter!=="all"&&(filter==="unread"?!(row.unread>0):filter!==current))continue;
        const item=document.createElement("article");item.className="share-row";
        const title=document.createElement("strong");
        title.textContent=String(row.name||"Mapa").slice(0,100);
        const info=document.createElement("p");info.className="share-muted";
        const status=expired?"Wygasła":row.status==="paused"?"Wstrzymana":row.status==="deleting"?"Usuwana":"Aktywna";
        const top=document.createElement("div");top.className="share-row-title";
        const badge=document.createElement("span");badge.className="share-publication-status";
        badge.dataset.status=current;badge.textContent=status;top.append(title,badge);
        info.textContent=shareBytes(row.bytes)+" · odsłony: "+Number(row.views||0)+
          " · ważność: "+shareDate(row.expiresAt)+" · uwagi: "+Number(row.notes||0)+
          " · nowe: "+Number(row.unread||0)+(row.protected?" · chronione kodem":"");
        const actions=document.createElement("div");actions.className="share-row-actions";
        const button=(label,fn)=>{const b=document.createElement("button");b.type="button";b.textContent=label;
          if(fn)b.addEventListener("click",fn);actions.append(b);return b;};
        if(!expired&&row.status!=="deleting"){
          button("Kopiuj link",async()=>{
            try{await navigator.clipboard.writeText(shareLink(row.id));shareFeedback("Link skopiowany.");}
            catch(_){shareFeedback("Nie udało się skopiować automatycznie. Link: "+shareLink(row.id));}
          });
          button(row.status==="paused"?"Wznów":"Wstrzymaj",async()=>{
            try{await request("/api/share/"+encodeURIComponent(row.id),{method:"PATCH",
              headers:{"Content-Type":"application/json"},
              body:JSON.stringify({action:row.status==="paused"?"resume":"pause"})});
              await shareList();
            }catch(e){shareFeedback(e.message,true);}
          });
        }
        const notes=document.createElement("section");notes.hidden=true;
        notes.className="share-notes-list";notes.setAttribute("aria-live","polite");
        if(row.status!=="deleting")button("Pokaż uwagi",async event=>{
          const control=event.currentTarget;
          control.disabled=true;notes.hidden=false;notes.textContent="Wczytywanie uwag…";
          try{
            const data=await request("/api/share/"+encodeURIComponent(row.id)+"/notes");
            notes.replaceChildren();
            if(!Array.isArray(data.notes)||!data.notes.length)notes.textContent="Brak zapisanych uwag.";
            for(const note of data.notes||[]){
              const entry=document.createElement("article"), heading=document.createElement("strong");
              const body=document.createElement("p"), anchor=document.createElement("small");
              heading.textContent=note.author+" (podpis odbiorcy) · "+shareDate(note.createdAt);
              body.textContent=note.text;
              anchor.textContent=note.anchor?.kind==="pin"
                ?"Pinezka · "+note.anchor.point.map(n=>Number(n).toFixed(2)).join(", ")
                :(note.anchor?.items||[]).map(f=>f.code+" · "+(f.label||"obiekt "+(f.index+1))).join("; ");
              const open=document.createElement("button"), thread=document.createElement("section");
              open.type="button";open.textContent="Otwórz wątek";thread.hidden=true;
              open.addEventListener("click",()=>showShareThread(thread,row.id,note.id));
              entry.append(heading,body,anchor,open,thread);notes.append(entry);
            }
          }catch(e){notes.textContent="Nie udało się pobrać uwag: "+e.message;}
          finally{control.disabled=false;control.textContent="Odśwież uwagi";}
        });
        if(row.status!=="deleting"&&data.codesSupported){
          const rename=button("Zmień nazwę");
          rename.className="share-rename-trigger";
          const form=shareRenameForm(row,rename);
          item.append(top,info,actions,form,notes);
          if(focusId===row.id)queueMicrotask(()=>rename.focus({preventScroll:true}));
          if(!expired&&row.status==="active")button(row.protected?"Wygeneruj nowy kod":"Włącz kod",async()=>{
            if(!confirm("Odbiorcy po tej zmianie będą potrzebować nowego kodu. Kontynuować?"))return;
            try{
              const response=await request("/api/share/"+encodeURIComponent(row.id),{method:"PATCH",
                headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"rotate-code"})});
              if(!showAccessCode(response.accessCode))throw Error("Nie udało się odczytać kodu. Wygeneruj kolejny.");
              await shareList();
            }catch(e){shareFeedback(e.message,true);}
          });
        }
        if(row.status!=="deleting"&&data.archivesSupported&&Number(row.notes)>0){
          for(const format of ["json","csv"])button("Eksport "+format.toUpperCase(),async event=>{
            const control=event.currentTarget;control.disabled=true;
            shareFeedback("Przygotowywanie archiwum…");
            try{await downloadShareArchive(row,format);shareFeedback("Archiwum pobrane na komputer.");}
            catch(e){shareFeedback(e.message,true);}
            finally{control.disabled=false;}
          });
        }
        button("Usuń",async()=>{
          if(!confirm("Usunąć publikację "+String(row.name||"Mapa")+"? Link przestanie działać, a kopia i jej uwagi znikną z serwera. Oryginał MAP pozostanie na komputerze."))return;
          try{await request("/api/share/"+encodeURIComponent(row.id),{method:"DELETE"});
            shareFeedback("Publikacja usunięta. Pamięć zwolniona.");await shareList();
          }catch(e){shareFeedback(e.message,true);}
        }).classList.add("danger");
        if(!item.firstChild)item.append(top,info,actions,notes);list.append(item);
      }
      if(!list.children.length)shareListMessage(list,"Brak wyników","Zmień filtr, żeby zobaczyć inne udostępnienia.");
    }catch(e){shareListMessage(list,"Nie udało się pobrać publikacji",e.message);}
  }
  async function openShare(){
    if(!ready)return;
    $("share-ownership").checked=false;
    $("share-protect").checked=false;
    $("share-orthophoto").checked=false;
    $("share-access-result").hidden=true;$("share-access-code").value="";
    shareDialog.showModal();
    $("share-created").hidden=true;
    shareFeedback("");
    shareSources();
    $("share-publish").disabled=true;
    try{
      const state=await request("/api/share/config");
      shareReady=!!state.configured;
      shareOrigin=state.baseUrl==="https://geostudio-share.nie-pyszcz.workers.dev"?"https://geostudio-share.pages.dev":(state.baseUrl||"");
      if(!shareReady)shareFeedback(state.message+" Możesz pobrać lokalny podgląd JSON.");
    }catch(e){shareReady=false;shareFeedback(e.message,true);}
    shareSources();
    await shareList();
  }
  $("share-open").addEventListener("click",openShare);
  $("share-scope").addEventListener("change",shareSources);
  $("share-source").addEventListener("change",()=>{
    if(shareCrop?.id!==$("share-source").value)shareCrop=null;
    shareSources();
  });
  $("share-choose-crop").addEventListener("click",chooseShareCrop);
  window.addEventListener("keydown",event=>{
    if(event.key==="Escape"&&sharePicking){
      event.preventDefault();sharePicking.editor.cancelShareArea();
    }
  });
  $("share-close").addEventListener("click",()=>{if(!shareBusy)shareDialog.close();});
  shareDialog.addEventListener("cancel",event=>{if(shareBusy)event.preventDefault();});
  $("share-refresh").addEventListener("click",shareList);
  $("share-filter").addEventListener("change",shareList);
  shareDialog.addEventListener("close",()=>{
    if(!sharePicking&&!shareDialog.open){$("share-access-code").value="";$("share-access-result").hidden=true;}
  });
  $("share-viewer-close").addEventListener("click",()=>$("share-viewer-dialog").close());
  $("share-preview").addEventListener("click",async()=>{
    if(shareBusy)return;
    let options;try{options=shareOptions();}catch(e){shareFeedback(e.message,true);return;}
    shareBusy=true;shareSources();shareFeedback("Przygotowywanie bezpiecznego podglądu…");
    try{
      const response=await fetch("/api/share/preview",{method:"POST",cache:"no-store",
        headers:{"X-GeoStudio-Token":token,"Content-Type":"application/json"},
        body:JSON.stringify(options)});
      if(!response.ok){const e=await response.json().catch(()=>({}));throw Error(e.detail||"HTTP "+response.status);}
      const snapshot=await response.json();
      const frame=$("share-viewer-frame");
      const loaded=new Promise(resolve=>frame.addEventListener("load",resolve,{once:true}));
      frame.src="/viewer.html";
      $("share-viewer-dialog").showModal();
      await loaded;
      frame.contentWindow.postMessage({type:"geostudio-local-share-preview",snapshot},"*");
      shareFeedback("Pokazano podgląd odbiorcy. Sprawdź atrybuty i ewidencję przed publikacją.");
    }catch(e){if($("share-viewer-dialog").open)$("share-viewer-dialog").close();shareFeedback(e.message,true);}
    finally{shareBusy=false;shareSources();}
  });
  $("share-export").addEventListener("click",async()=>{
    if(shareBusy)return;
    shareBusy=true;shareSources();shareFeedback("Przygotowywanie podglądu…");
    try{
      const response=await fetch("/api/share/preview",{method:"POST",cache:"no-store",
        headers:{"X-GeoStudio-Token":token,"Content-Type":"application/json"},
        body:JSON.stringify(shareOptions())});
      if(!response.ok){const e=await response.json().catch(()=>({}));throw Error(e.detail||"HTTP "+response.status);}
      const blob=await response.blob(),url=URL.createObjectURL(blob);
      const a=document.createElement("a");a.href=url;a.download="geostudio-share.json";
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1200);
      shareFeedback("Pobrano podgląd JSON. Sprawdź jego zawartość przed publikacją.");
    }catch(e){shareFeedback(e.message,true);}
    finally{shareBusy=false;shareSources();}
  });
  $("share-publish").addEventListener("click",async()=>{
    if(shareBusy||!shareReady)return;
    let options;try{options=shareOptions();}catch(e){shareFeedback(e.message,true);return;}
    if(!confirm((options.crop?"Opublikować tylko zaznaczony wycinek mapy? ":"Opublikować podgląd całej mapy? ")+"Każdy, kto otrzyma link, będzie mógł zobaczyć "+(options.includeAttributes?"atrybuty A1–A6/TX":"geometrię")+(options.includeInventory?" oraz powierzchnie ewidencyjne i Ls":"")+(options.includeOwnership?" oraz kolorowanie ewidencyjne":"")+". Bez możliwości edycji." +(options.protectShare?" Do otwarcia będzie potrzebny kod.":"")
      +(options.orthoEpsg?" Odbiorca będzie mógł włączyć ortofotomapę Geoportalu.":"")
      +(options.allowNotes?(options.protectShare?" Odbiorcy z kodem mogą wysłać Ci uwagę.":" Każdy z linkiem może wysłać Ci uwagę."):"")))return;
    shareBusy=true;shareSources();shareFeedback("Publikowanie mapy…");
    try{
      const result=await request("/api/share/publish",{method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify(options)});
      if(!/^[A-Za-z0-9_-]{20,64}$/.test(result.id))throw Error("Nieprawidłowy identyfikator publikacji.");
      $("share-created-link").value=shareLink(result.id);
      $("share-created").hidden=false;
      if(result.accessCode)showAccessCode(result.accessCode);
      if(options.protectShare&&!result.accessCode)
        shareFeedback("Publikacja powstała bez potwierdzonego kodu. Włącz kod przed wysłaniem linku.",true);
      else if(options.allowNotes&&result.allowNotes!==true)
        shareFeedback("Mapa opublikowana, ale serwer nie potwierdził przyjmowania uwag.",true);
      else shareFeedback("Mapa opublikowana. "+shareBytes(result.bytes)+" w chmurze.");
      await shareList();
    }catch(e){shareFeedback(e.message,true);}
    finally{shareBusy=false;shareSources();}
  });
  $("share-copy-new").addEventListener("click",async()=>{
    try{await navigator.clipboard.writeText($("share-created-link").value);shareFeedback("Link skopiowany.");}
    catch(_){$("share-created-link").focus();$("share-created-link").select();shareFeedback("Zaznaczony link możesz skopiować skrótem Ctrl+C.");}
  });
  async function boot(){
    try{
      const result=await request("/api/documents");
      limit=result.limit||10;
      ready=true;
      await syncAccess();
      void refreshInbox();
      setInterval(()=>{if(!document.hidden)void refreshInbox();},90000);
      setInterval(syncAccess,3000);
      for(const id of result.documents)append(id);
      if(tabs.size)select([...tabs.keys()][0]);else await newTab();
      updateControls();
      await Promise.all([...tabs.values()].map(tab=>tab.loaded));
      if(!startupUsed){
        const available=await refreshRecovery(true).catch(e=>{error("Kopie awaryjne: "+e.message);return false;});
        if(available&&!startupUsed){
          startupRecoveryPrompt=true;
          try{
            const closed=new Promise(resolve=>recoveryDialog.addEventListener("close",resolve,{once:true}));
            recoveryDialog.showModal();
            await closed;
          }finally{startupRecoveryPrompt=false;}
        }
      }else refreshRecovery().catch(()=>{});
      initVersionBadge();
    }catch(e){error(e.message);}
  }
  boot();
})();
