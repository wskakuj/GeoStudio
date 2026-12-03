/* Offline Academy: local lesson data, visual demonstrations and verified practice.
   Training uses only a separate synthetic MAP. The engine never edits a map. */
(function(root,factory){
  const api=factory();
  if(typeof module==="object"&&module.exports)module.exports=api;
  else root.GeoStudioAcademy=api;
})(typeof globalThis!=="undefined"?globalThis:this,function(){
  "use strict";
  const progressKey="geostudio.academy.progress.v1";
  const lessons=[
    {id:"navigation",number:"01",title:"Pierwsze kroki na mapie",time:"2 min",icon:"navigation",
      desc:"Przybliż widok i wróć do całej mapy.",demo:"Przybliż kółkiem myszy → dopasuj całą mapę.",
      steps:[
        {title:"Przybliż mapę",text:"Najedź kursorem na wydzielenie i obróć kółko myszy, aby zmienić przybliżenie.",hint:"Kółko w górę przybliża, w dół oddala. Punkt pod kursorem pozostaje w miejscu.",target:"map-canvas",check:"zoom"},
        {title:"Wróć do pełnego widoku",text:"Kliknij Dopasuj całą mapę albo użyj skrótu.",shortcut:"fit",hint:"Przycisk dopasowania jest na pasku narzędzi widoku.",target:"tool-fit",check:"fit"}
      ]},
    {id:"selection",number:"02",title:"Wybieranie i blokowanie",time:"3 min",icon:"selection",
      desc:"Zaznacz wydzielenia 5310 i otwórz menu grupy.",demo:"Kliknij wydzielenie → B → kliknij drugie → PPM.",
      steps:[
        {title:"Zaznacz wydzielenie",text:"Włącz zaznaczanie i kliknij wewnątrz jednego z obrysów z etykietą 70a, 70b, 70c lub 71a.",shortcut:"select",hint:"Inspektor po prawej pokaże kod 5310 i atrybut A1.",target:"map-canvas",check:"selected"},
        {title:"Zachowaj pierwsze zaznaczenie",text:"Naciśnij skrót blokowania, a następnie kliknij inne wydzielenie.",shortcut:"pin",hint:"B (domyślnie) utrwala wybrany obiekt. Licznik zaznaczenia powinien pokazać co najmniej dwa.",target:"selection-count",check:"group"},
        {title:"Otwórz menu całej grupy",text:"Kliknij prawym przyciskiem myszy na jednym z zaznaczonych wydzieleń. Niczego nie usuwaj.",hint:"Nagłówek menu to „Zaznaczone obiekty”. Dostępna jest m.in. zbiorowa zmiana A1/A2.",target:"map-canvas",check:"menu"}
      ]},
    {id:"drawing",number:"03",title:"Narysuj wydzielenie 5310",time:"4 min",icon:"drawing",
      desc:"Wkreśl własny poligon w pustej części mapy.",demo:"Włącz rysowanie → kliknij węzły → zakończ → zapisz A1.",
      steps:[
        {title:"Włącz rysowanie poligonu",text:"Wybierz narzędzie Rysuj poligon na wstążce lub użyj skrótu.",shortcut:"draw",hint:"Narzędzie znajduje się w części Wkreślanie. Pływający przycisk rysowania też działa.",target:"float-draw",check:"draw"},
        {title:"Wyznacz obrys",text:"W pustej, dolnej prawej części mapy kliknij co najmniej trzy różne punkty, nie przecinając istniejących wydzieleń.",hint:"Najłatwiej narysować niewielki prostokąt. Nie klikaj dokładnie na istniejących granicach.",target:"map-canvas",check:"points"},
        {title:"Zapisz poligon",text:"Zakończ szkic, wybierz kod 5310, wpisz nowe A1 (np. 71b) i zatwierdź. Program sprawdzi geometrię.",shortcut:"finishSketch",hint:"Domyślnie Enter kończy szkic, a w oknie atrybutów kolejny Enter zapisuje obiekt.",target:"map-canvas",check:"created"}
      ]}
  ];
  function lessonFor(id){return lessons.find(lesson=>lesson.id===id);}
  function makeSession(id,snapshot){
    if(!lessonFor(id)||!snapshot?.token)return null;
    return {id,token:snapshot.token,index:0,events:{zoom:false,fit:false,menu:false,created:false},complete:false};
  }
  function matches(check,s,e){
    switch(check){
      case "zoom":return e.zoom;
      case "fit":return e.fit;
      case "selected":return s.code==="5310"&&s.selected>=1;
      case "group":return s.pinned>=1&&s.selected>=2&&s.group5310;
      case "menu":return e.menu;
      case "draw":return s.tool==="draw"||e.created;
      case "points":return s.drawCount>=3||e.created;
      case "created":return e.created;
      default:return false;
    }
  }
  // Pure transition: progress is derived from the real editor, never a "Next" click.
  function advance(session,snapshot,event,value){
    if(!session||session.complete||snapshot?.token!==session.token)return session;
    const lesson=lessonFor(session.id);
    if(!lesson)return session;
    const events={...session.events};
    if(event==="zoom")events.zoom=true;
    if(event==="fit"&&events.zoom)events.fit=true;
    if(event==="groupMenu"&&snapshot.selected>=2&&snapshot.pinned>=1&&snapshot.group5310)events.menu=true;
    if(event==="created"&&value==="5310")events.created=true;
    let index=session.index;
    while(index<lesson.steps.length&&matches(lesson.steps[index].check,snapshot,events))index++;
    return {...session,index,events,complete:index===lesson.steps.length};
  }
  function safeProgress(storage){
    try{
      const data=JSON.parse(storage.getItem(progressKey)||"[]");
      return new Set(Array.isArray(data)?data.filter(id=>lessonFor(id)):[]);
    }catch(_){return new Set();}
  }
  function saveProgress(storage,id){
    const done=safeProgress(storage);if(lessonFor(id))done.add(id);
    try{storage.setItem(progressKey,JSON.stringify([...done]));}catch(_){}
    return done;
  }

  // Drawn diagrams, not recordings; the animated action is local CSS only.
  const background='<rect width="480" height="270" fill="#eef2e7"/><path d="M28 34H452V236H28Z M260 34V236" fill="none" stroke="#647c62" stroke-width="3"/>'+
    '<g fill="#d2e4c9" stroke="#849980" stroke-width="2"><path d="M45 51L145 51L155 127L45 132Z"/><path d="M45 145L157 142L150 218L45 218Z"/><path d="M169 51L241 51L241 132L170 127Z"/><path d="M277 51L434 51L434 131L277 131Z"/></g>'+
    '<g font-size="15" font-weight="600" fill="#ad3535" text-anchor="middle"><text x="100" y="95">70b</text><text x="100" y="183">70a</text><text x="204" y="96">70c</text><text x="355" y="95">71a</text></g>';
  const cursor='<path d="M0 0L0 20L5 15L10 25L14 23L9 13L16 13Z" fill="#152639" stroke="#fff" stroke-width="1.5"/>';
  function demo(id){
    const extra=id==="navigation"?
      '<g class="academy-demo-zoom"><circle cx="100" cy="95" r="32" fill="#4083de" opacity=".15"/><circle cx="100" cy="95" r="25" fill="none" stroke="#2868c8" stroke-width="3"/></g><g transform="translate(104 96)">'+cursor+'</g><g class="academy-demo-wheel"><rect x="202" y="172" width="72" height="48" rx="8" fill="#182b3c"/><text x="238" y="202" fill="white" text-anchor="middle" font-size="17">Kółko</text></g>':
      id==="selection"?
      '<path class="academy-demo-first" d="M45 51L145 51L155 127L45 132Z" fill="#6fa9ff" fill-opacity=".7" stroke="#2763cf" stroke-width="3"/><path class="academy-demo-second" d="M45 145L157 142L150 218L45 218Z" fill="#6fa9ff" fill-opacity=".7" stroke="#2763cf" stroke-width="3"/><g class="academy-demo-key"><rect x="177" y="157" width="44" height="36" rx="6" fill="#1e3347"/><text x="199" y="180" text-anchor="middle" font-size="19" fill="white">B</text></g><g class="academy-demo-menu"><rect x="167" y="86" width="220" height="80" rx="9" fill="#1e3347"/><g fill="white" font-size="12"><text x="178" y="106" font-weight="700">Zaznaczone obiekty · 2</text><text x="178" y="127">Ustaw A1 wszystkim…</text><text x="178" y="147">Ustaw A2 wszystkim…</text></g></g><g class="academy-demo-pointer">'+cursor+'</g>':
      '<path class="academy-demo-polygon" d="M290 156L415 154L426 218L288 218Z" fill="#78c9ac" stroke="#167f64" stroke-width="3"/><path class="academy-demo-sketch" d="M290 156L415 154L426 218L288 218L290 156" fill="none" stroke="#1766d0" stroke-width="4" pathLength="100"/><g fill="#fff" stroke="#1766d0" stroke-width="2"><circle cx="290" cy="156" r="4"/><circle cx="415" cy="154" r="4"/><circle cx="426" cy="218" r="4"/><circle cx="288" cy="218" r="4"/></g><g class="academy-demo-drawcursor">'+cursor+'</g><g class="academy-demo-confirm"><rect x="275" y="185" width="172" height="43" rx="8" fill="#1e3347"/><text x="287" y="203" fill="white" font-size="12">Enter · A1: 71b</text><text x="287" y="219" fill="#8fe0cd" font-size="12">✓ Zapisano poligon 5310</text></g>';
    return '<svg viewBox="0 0 480 270" role="img" aria-label="Poglądowa animacja czynności na mapie">'+background+extra+'</svg>';
  }

  function attach(options){
    const doc=document,$=id=>doc.getElementById(id);
    let session=null,timer=null,highlight=null,lastRendered=-1,storage=null,opening=false,selected=lessons[0].id;
    let completionSaved=false,transientDone=new Set();
    try{storage=window.localStorage;}catch(_){}
    const dialog=doc.createElement("dialog");dialog.id="academy-dialog";dialog.setAttribute("aria-labelledby","academy-title");
    dialog.innerHTML='<header class="academy-head"><div><small>GEOSTUDIO · CENTRUM NAUKI</small><h2 id="academy-title">Akademia GeoStudio</h2><p>Obejrzyj, wykonaj i naucz się na mapie szkoleniowej.</p></div><button type="button" class="academy-icon" id="academy-close" aria-label="Zamknij Akademię">×</button></header>'+
      '<div class="academy-layout"><aside class="academy-library"><div class="academy-progress" id="academy-progress"></div><label for="academy-search">Znajdź lekcję</label><input id="academy-search" type="search" placeholder="Np. rysowanie, B…" autocomplete="off"><div id="academy-lessons" class="academy-lessons"></div><p class="academy-soon">W kolejnych etapach: atrybuty, węzły, enklawy, oddziały, literowanie i kontrola topologii.</p></aside>'+
      '<section class="academy-preview"><div id="academy-preview-top"></div><div class="academy-animation" id="academy-animation"></div><div class="academy-animation-tools"><span>Animacja poglądowa · bez dźwięku</span><button type="button" id="academy-replay">↻ Powtórz animację</button><button type="button" id="academy-pause" aria-pressed="false">Wstrzymaj</button></div><p id="academy-demo-text"></p><ol id="academy-step-list"></ol><div class="academy-note">Ćwiczysz na osobnej, syntetycznej mapie. Twoje otwarte mapy nie są modyfikowane.</div><button type="button" id="academy-start" class="academy-primary">Rozpocznij ćwiczenie na mapie</button><p id="academy-status" role="status" aria-live="polite"></p></section></div>';
    const panel=doc.createElement("aside");panel.id="academy-coach";panel.hidden=true;panel.setAttribute("aria-label","Instruktor Akademii");
    panel.innerHTML='<header><span>AKADEMIA · MAPA SZKOLENIOWA</span><button type="button" id="academy-move" title="Przenieś instruktor na drugą stronę" aria-label="Przenieś instruktor">⇄</button><button type="button" id="academy-stop" title="Zakończ instruktaż" aria-label="Zakończ instruktaż">×</button></header><div class="academy-coach-body"><div id="academy-coach-progress"></div><div class="academy-track"><div id="academy-coach-bar"></div></div><h3 id="academy-coach-title" aria-live="polite"></h3><p id="academy-coach-text"></p><kbd id="academy-coach-key" hidden></kbd><p id="academy-coach-hint" hidden></p><footer><button type="button" id="academy-hint">Podpowiedź</button><button type="button" id="academy-catalog">Katalog lekcji</button></footer></div>';
    doc.body.append(dialog,panel);
    function done(){return new Set([...safeProgress(storage),...transientDone]);}
    function clearHighlight(){if(highlight)highlight.classList.remove("academy-highlight");highlight=null;}
    function showTarget(id){
      clearHighlight();
      const el=id&&$(id);
      if(el&&el.getClientRects().length){highlight=el;el.classList.add("academy-highlight");}
    }
    function renderLibrary(){
      const completed=done(),query=$("academy-search").value.trim().toLocaleLowerCase("pl-PL");
      $("academy-progress").textContent="Ukończone lekcje: "+completed.size+" / "+lessons.length;
      const list=$("academy-lessons");list.replaceChildren();
      for(const lesson of lessons){
        if(query&&!(lesson.title+" "+lesson.desc+" "+lesson.demo+" "+lesson.steps.map(s=>s.title+" "+s.text).join(" ")).toLocaleLowerCase("pl-PL").includes(query))continue;
        const b=doc.createElement("button"),n=doc.createElement("span"),info=doc.createElement("span"),title=doc.createElement("strong"),sub=doc.createElement("small");
        b.type="button";b.className="academy-lesson";b.setAttribute("aria-pressed",String(selected===lesson.id));
        n.className="academy-number";n.textContent=completed.has(lesson.id)?"✓":lesson.number;
        title.textContent=lesson.title;sub.textContent=lesson.time+" · "+(completed.has(lesson.id)?"Ukończona":"Podstawy");
        info.append(title,sub);b.append(n,info);b.addEventListener("click",()=>{selected=lesson.id;renderLibrary();renderPreview();});list.append(b);
      }
      if(!list.children.length){const empty=doc.createElement("p");empty.textContent="Brak pasujących lekcji.";list.append(empty);}
    }
    function renderPreview(){
      const lesson=lessonFor(selected);
      const top=$("academy-preview-top");top.replaceChildren();
      const tag=doc.createElement("small"),title=doc.createElement("h3"),desc=doc.createElement("p");
      tag.textContent="LEKCJA "+lesson.number+" · "+lesson.time;title.textContent=lesson.title;desc.textContent=lesson.desc;top.append(tag,title,desc);
      $("academy-animation").innerHTML=demo(selected);$("academy-animation").classList.remove("paused");
      $("academy-pause").textContent="Wstrzymaj";$("academy-pause").setAttribute("aria-pressed","false");
      $("academy-demo-text").textContent=lesson.demo;
      const list=$("academy-step-list");list.replaceChildren();
      for(const step of lesson.steps){const li=doc.createElement("li");li.textContent=step.title;list.append(li);}
      $("academy-status").textContent="";
    }
    function openCatalog(){
      if(dialog.open)return;
      $("academy-search").value="";renderLibrary();renderPreview();dialog.showModal();
    }
    function end(){
      if(timer!==null)clearInterval(timer);timer=null;
      session=null;completionSaved=false;lastRendered=-1;panel.hidden=true;clearHighlight();
    }
    function renderCoach(){
      const lesson=lessonFor(session.id),finished=session.complete,step=lesson.steps[session.index];
      $("academy-coach-progress").textContent=finished?"Ukończono lekcję "+lesson.number:"Krok "+(session.index+1)+" z "+lesson.steps.length+" · "+lesson.title;
      // Use CSS classes instead of inline styles (strict local CSP).
      $("academy-coach-bar").className=finished?"academy-full":"academy-part-"+Math.floor(session.index*6/lesson.steps.length);
      $("academy-coach-title").textContent=finished?"Świetnie, lekcja ukończona!":step.title;
      $("academy-coach-text").textContent=finished?"Wykonano wszystkie zadania w edytorze. Możesz dalej ćwiczyć lub otworzyć następną lekcję z katalogu.":step.text;
      const key=$("academy-coach-key");
      key.hidden=finished||!step.shortcut;key.textContent=key.hidden?"":options.shortcut(step.shortcut);
      $("academy-coach-hint").hidden=true;$("academy-coach-hint").textContent=finished?"":step.hint;
      $("academy-hint").hidden=finished;
      showTarget(finished?null:step.target);
      lastRendered=session.index;
    }
    function tick(event,value){
      if(!session)return;
      const snapshot=options.snapshot();
      if(snapshot.token!==session.token){end();return;}
      if(session.complete)return;
      session=advance(session,snapshot,event,value);
      if(lastRendered!==session.index)renderCoach();
      if(session.complete){
        if(!completionSaved){transientDone.add(session.id);saveProgress(storage,session.id);completionSaved=true;}
        if(timer!==null)clearInterval(timer);timer=null;clearHighlight();
      }else{
        const step=lessonFor(session.id).steps[session.index];
        const key=$("academy-coach-key");
        if(step.shortcut)key.textContent=options.shortcut(step.shortcut);
      }
    }
    // Never let an optional tutorial failure interrupt a map transaction.
    function record(event,value){try{tick(event,value);}catch(_){end();}}
    function start(id){
      const initial=makeSession(id,options.snapshot());
      if(!initial)return false;
      end();session=initial;selected=id;panel.hidden=false;renderCoach();
      timer=setInterval(()=>record(),180);return true;
    }
    $("btn-academy")?.addEventListener("click",openCatalog);
    $("empty-academy")?.addEventListener("click",openCatalog);
    $("academy-close").addEventListener("click",()=>{if(!opening)dialog.close();});
    dialog.addEventListener("cancel",ev=>{if(opening)ev.preventDefault();});
    $("academy-search").addEventListener("input",renderLibrary);
    $("academy-replay").addEventListener("click",renderPreview);
    $("academy-pause").addEventListener("click",()=>{
      const paused=$("academy-animation").classList.toggle("paused");
      $("academy-pause").textContent=paused?"Wznów":"Wstrzymaj";$("academy-pause").setAttribute("aria-pressed",String(paused));
    });
    $("academy-start").addEventListener("click",async()=>{
      if(opening)return;
      opening=true;const chosen=selected;
      $("academy-start").disabled=true;$("academy-close").disabled=true;
      $("academy-status").textContent="Otwieram osobną mapę szkoleniową…";
      try{
        const ok=await options.openTraining(chosen);
        if(!ok)throw Error("Nie otwarto mapy. Sprawdź limit zakładek i dostęp do programu.");
        dialog.close();
      }catch(error){$("academy-status").textContent=error.message||String(error);}
      finally{opening=false;$("academy-start").disabled=false;$("academy-close").disabled=false;}
    });
    $("academy-stop").addEventListener("click",end);
    $("academy-move").addEventListener("click",()=>panel.classList.toggle("academy-right"));
    $("academy-catalog").addEventListener("click",()=>{end();openCatalog();});
    $("academy-hint").addEventListener("click",()=>{$("academy-coach-hint").hidden=!$("academy-coach-hint").hidden;});
    window.addEventListener("pagehide",end);
    return {start,record,openCatalog,reset:end};
  }
  return {lessons,makeSession,advance,safeProgress,saveProgress,attach};
});
