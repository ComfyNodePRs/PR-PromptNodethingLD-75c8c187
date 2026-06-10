/**
 * CinematicPromptLD — ComfyUI Node UI (V1 + V3 compatible) — v4 SLATE SKIN
 * CSS-variable theming: node colour changes re-theme instantly, no re-render,
 * even mid-stream. Viewfinder image gate, filmstrip timeline, REC status,
 * pill toggles, slate header. Floor re-measured every render (no overflow).
 * LoRa-Daddy toolkit
 *
 * v3 — streaming overhaul:
 *  • Generation streams in live over SSE (/generate_stream) — tokens land in
 *    the output box as Gemma writes them, status line shows each phase
 *    (VRAM flush → boot countdown → generating) instead of a 3-minute blank.
 *  • Generate becomes ■ Stop mid-run — aborting the fetch closes the upstream
 *    llama connection, which cancels the decode server-side.
 *  • REFINE row: type "make beat 2 slower" and the previous prompt goes back
 *    as a multi-turn revision instead of a from-scratch regen.
 *  • BEAT TIMELINE: [Xs–Xs] markers are parsed live into a proportional
 *    film-strip above the output; segments build as beats stream in; click a
 *    segment to jump the textarea to that beat.
 */

import { app } from "../../scripts/app.js";

// ── Accent palettes — bg/panel/border derived live from node.color at runtime ──
const ACCENTS = {
  "Violet": { accent:"#a78bfa", text:"#ede9ff", muted:"#7060a0", glow:"rgba(167,139,250,0.22)" },
  "Ember":  { accent:"#ffaa55", text:"#fff4e8", muted:"#9a7040", glow:"rgba(255,170,85,0.22)" },
  "Lime":   { accent:"#7fff5a", text:"#f0ffe8", muted:"#608050", glow:"rgba(127,255,90,0.20)" },
  "Rose":   { accent:"#ff5570", text:"#ffe8ec", muted:"#a05060", glow:"rgba(255,85,112,0.22)" },
  "Cyan":   { accent:"#40ffee", text:"#e0fffc", muted:"#409090", glow:"rgba(64,255,238,0.20)" },
  "White":  { accent:"#e8e8e8", text:"#ffffff", muted:"#707070", glow:"rgba(255,255,255,0.12)" },
  "Blue":   { accent:"#5599ff", text:"#e8eeff", muted:"#5060a0", glow:"rgba(85,153,255,0.22)" },
  "Gold":   { accent:"#ffcc44", text:"#fff8e0", muted:"#9a7a30", glow:"rgba(255,204,68,0.20)" },
};

// ── Derive bg/panel/input/border from a hex colour ────────────────────────────
function hexToRgb(h){
  h=h.replace("#","");
  if(h.length===3) h=h[0]+h[0]+h[1]+h[1]+h[2]+h[2];
  return [parseInt(h.slice(0,2),16),parseInt(h.slice(2,4),16),parseInt(h.slice(4,6),16)];
}
function rgbToHex(r,g,b){
  return "#"+[r,g,b].map(v=>Math.max(0,Math.min(255,Math.round(v))).toString(16).padStart(2,"0")).join("");
}
function adjustBrightness(hex, delta){
  const [r,g,b]=hexToRgb(hex);
  return rgbToHex(r+delta,g+delta,b+delta);
}
function buildSC(nodeColor, nodeBgColor, accentKey){
  // node.color = header colour, node.bgcolor = body colour
  // Fall back gracefully if node colours not set yet
  const body   = nodeBgColor || nodeColor || "#1a1a1a";
  const header = nodeColor   || adjustBrightness(body, 12);
  const acc    = ACCENTS[accentKey] || ACCENTS["Violet"];
  return {
    bg:     body,
    panel:  header,
    border: adjustBrightness(body, 20),
    input:  adjustBrightness(body, -8),
    accent: acc.accent,
    text:   acc.text,
    muted:  acc.muted,
    glow:   acc.glow,
  };
}
const FONTS = {
  "Syne":"'Syne',sans-serif","DM Mono":"'DM Mono',monospace",
  "Playfair":"'Playfair Display',serif","Space Mono":"'Space Mono',monospace",
  "Rajdhani":"'Rajdhani',sans-serif",
};
const LTX_RES = [
  // 1080p tier
  [1920,1088],[1088,1920],
  // 720p tier
  [1280,704],[704,1280],
  // Standard
  [1216,704],[1088,704],[1056,640],[992,608],[896,608],[896,544],[832,544],[800,512],
  [768,512],[736,480],[704,480],[704,448],[672,448],[640,416],[640,384],[608,384],
  [576,384],[576,352],[544,352],[512,352],[512,320],[480,320],[480,288],[448,288],
  [704,1216],[608,1056],[544,896],[480,832],[416,768],[384,672],[352,608],[320,544],
  [288,512],[288,480],
  // Square
  [1024,1024],[768,768],[704,704],[640,640],[576,576],[512,512],
];
function bestLTX(w,h){
  if(!w||!h)return[512,512];
  const r=w/h;let b=LTX_RES[0],bs=Infinity;
  for(const[rw,rh]of LTX_RES){
    const rd=Math.abs(r-rw/rh)*10.0;
    const pd=Math.abs(w*h-rw*rh)/(w*h)*0.5;
    const sp=Math.max(0,(w*h-rw*rh))/(w*h)*2.0;
    const s=rd+pd+sp;
    if(s<bs){bs=s;b=[rw,rh];}
  }
  return b;
}
function ltxF(d,f){const r=Math.round(d*f);return Math.floor((r-1)/8)*8+1;}

if(!document.getElementById("cld-gf")){
  const s=document.createElement("style");s.id="cld-gf";
  s.textContent=`@import url('https://fonts.googleapis.com/css2?family=Syne:wght@400;600;700;800&family=DM+Mono:wght@300;400;500&family=Playfair+Display:wght@400;600&family=Space+Mono:wght@400;700&family=Rajdhani:wght@400;500;600;700&display=swap');`;
  document.head.appendChild(s);
}

// Fully hidden — no pin, no body
const HIDE_FULL = ["model_file","mmproj_file","shot_type","dialogue","pov",
                   "user_intent","lora_triggers","confirmed_prompt","image_b64",
                   "image_filename","native_w","native_h",
                   "res_scale","video_mode","t2v_orientation"];

function hideWidget(w){
  if(!w) return;
  // v3 / Nodes 2.0 compatible — do NOT set w.type="hidden", breaks v3 rendering
  w.hidden = true;
  if(!w.options) w.options = {};
  w.options.hidden = true;
  w.computeSize = () => [0, 0];
  w.serializeValue = undefined; // don't block serialisation but stop layout measurement
  if(w.element) w.element.style.display = "none";
  setTimeout(()=>{ if(w.element) w.element.style.display = "none"; }, 0);
}

app.registerExtension({
  name:"LoRaDaddy.CinematicPromptLD",

  async beforeRegisterNodeDef(nodeType, nodeData, app){
    if(nodeData.name!=="CinematicPromptLD") return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function(){
      if(onNodeCreated) onNodeCreated.apply(this, arguments);
      // Hide widgets at construction time — before any layout pass
      for(const w of this.widgets||[]){
        if(HIDE_FULL.includes(w.name)) hideWidget(w);
      }
    };
    // Suppress IS_CHANGED-triggered autosave spam — node always re-runs anyway
    nodeType.prototype.isVirtualNode = false;
  },

  async nodeCreated(node){
    if(node.comfyClass!=="CinematicPromptLD")return;

    // Belt-and-braces hide in nodeCreated (covers late widget creation)
    for(const w of node.widgets||[]){ if(HIDE_FULL.includes(w.name)) hideWidget(w); }

    // ── State ─────────────────────────────────────────────────────────────
    let accent="Violet", font="Syne", textSize="S";
    let confirmed=false, generating=false, abortCtrl=null;
    let prompt="", imgDataUrl=null, imgW=0, imgH=0, resScale=1.0, nativeW=0, nativeH=0;
    let intentVal="", loraVal="";
    let videoMode="i2v", t2vOrientation="Portrait 9:16  (1088×1920)";
    let choreograph=true, plannedBeats=null;   // v3.1 — locked camera plan from the pre-pass

    function gw(n){return node.widgets?.find(w=>w.name===n);}
    function sw(n,v){const w=gw(n);if(w)w.value=v;}
    function wc(t){return t.trim()?t.trim().split(/\s+/).length:0;}

    // ── Beat timeline — parse [Xs–Xs] markers from the prompt ─────────────────
    function parseBeats(t){
      const out=[]; const re=/\[\s*(\d+(?:\.\d+)?)\s*s?\s*[–\-—~]\s*(\d+(?:\.\d+)?)\s*s\s*\]/g;
      let m; while((m=re.exec(t))) out.push({t0:parseFloat(m[1]),t1:parseFloat(m[2]),idx:m.index});
      return out;
    }
    function timelineHTML(t,dur){
      const beats=parseBeats(t);
      // Before prose arrives, the choreography plan draws a ghost skeleton —
      // the clip's camera structure is visible before a single word streams.
      const src=beats.length?beats:(plannedBeats||[]).map(b=>({t0:b.t0,t1:b.t1,idx:-1,ghost:true}));
      if(!src.length) return `<div class="ctlempty">beat timeline builds here as the prompt streams</div>`;
      return `<div class="ctlbar">`+src.map((b,i)=>{
        const span=Math.max(0.5,(b.t1-b.t0)||1);
        const p=plannedBeats&&plannedBeats[i];
        const mv=p&&p.move?`<span class="ctlm">${p.move}</span>`:"";
        const tip=`Beat ${i+1}: ${b.t0}–${b.t1}s`
          +(p?` — ${p.move}${p.position?" · "+p.position:""}${p.pace?" · "+p.pace:""}`:"")
          +(b.ghost?" (planned)":" — click to jump");
        return `<div class="ctlseg${b.ghost?" ghost":""}" data-pos="${b.idx}" style="flex:${span} 1 0;" title="${tip}"><span class="ctlt">${b.t0}–${b.t1}s</span>${mv}</div>`;
      }).join("")+`</div>`;
    }
    function bindTimeline(){
      container.querySelectorAll(".ctlseg").forEach(s=>s.onclick=()=>{
        const pos=parseInt(s.dataset.pos);
        if(isNaN(pos)||pos<0)return;            // ghost (plan-only) segments don't jump
        const oe=container.querySelector("#coutput"); if(!oe)return;
        oe.focus(); oe.setSelectionRange(pos,pos);
        const lines=oe.value.slice(0,pos).split("\n").length-1;
        const lh=parseFloat(getComputedStyle(oe).lineHeight)||18;
        oe.scrollTop=Math.max(0,lines*lh-20);
      });
    }
    // Refine row appears once a prompt exists; growing chrome re-measures floor.
    let _lastHadPrompt=null;
    function refreshRefineRow(){
      const row=container.querySelector("#crefrow");
      const has=!!prompt.trim();
      if(row)row.style.display=has?"":"none";
      if(has!==_lastHadPrompt){
        _lastHadPrompt=has;
        requestAnimationFrame(()=>{measureFloor();fitContainer();});
      }
    }
    // Live UI sync during streaming + after edits: textarea, word count, timeline.
    function updateLiveUI(text){
      const oe=container.querySelector("#coutput");
      if(oe&&generating){oe.value=text;oe.scrollTop=oe.scrollHeight;}
      const wcel=container.querySelector("#cwc");
      if(wcel)wcel.textContent=`${wc(text)} words`;
      const tl=container.querySelector("#ctl");
      if(tl){tl.innerHTML=timelineHTML(text,getDur());bindTimeline();}
    }

    // ── Restore persisted state from widget values (survives page nav) ────────
    // Widgets are serialized in graph JSON even when hidden — read them back
    function restoreFromWidgets(){
      const cp = gw("confirmed_prompt")?.value||"";
      const b64      = gw("image_b64")?.value||"";
      const rs = parseFloat(gw("res_scale")?.value||1.0);
      const ui = gw("user_intent")?.value||"";
      const lt = gw("lora_triggers")?.value||"";

      if(cp)  prompt = cp;
      if(rs)  resScale = rs;
      if(ui && ui!=="0" && isNaN(parseFloat(ui))) intentVal = ui;
      if(lt && lt!=="0" && isNaN(parseFloat(lt))) loraVal = lt;

      if(b64 && b64.startsWith("data:")){
        imgDataUrl = b64;
        // Prefer the persisted TRUE native dims (C1). Fall back to thumbnail's
        // own dims only if native widgets are absent (old workflows).
        const nw = parseInt(gw("native_w")?.value||0);
        const nh = parseInt(gw("native_h")?.value||0);
        if(nw>0 && nh>0){
          nativeW=nw; nativeH=nh; imgW=nw; imgH=nh; render();
        }else{
          const tmp=new Image();
          tmp.onload=()=>{ imgW=tmp.naturalWidth; imgH=tmp.naturalHeight; nativeW=imgW; nativeH=imgH; render(); };
          tmp.src=b64;
        }
      }
    }

    // ── Persist preferences ────────────────────────────────────────────────
    const LS_KEY="cld_prefs";
    function loadPrefs(){ try{return JSON.parse(localStorage.getItem(LS_KEY)||"{}");}catch{return{};} }
    function savePrefs(p){ try{localStorage.setItem(LS_KEY,JSON.stringify({...loadPrefs(),...p}));}catch{} }
    const prefs=loadPrefs();
    if(prefs.accent)         accent         = prefs.accent;
    if(prefs.font)           font           = prefs.font;
    if(prefs.textSize)       textSize       = prefs.textSize;
    if(prefs.videoMode)      videoMode      = prefs.videoMode;
    if(prefs.t2vOrientation) t2vOrientation = prefs.t2vOrientation;
    if(prefs.choreograph!==undefined) choreograph = !!prefs.choreograph;

    // ── Hide native widgets ────────────────────────────────────────────────
    // Retry for any widgets added late
    [100,300].forEach(t=>setTimeout(()=>{
      for(const w of node.widgets||[]){ if(HIDE_FULL.includes(w.name)) hideWidget(w); }
    },t));

    // Restore model prefs after hide (widgets must exist)
    setTimeout(()=>{
      if(prefs.model_file)  sw("model_file",  prefs.model_file);
      if(prefs.mmproj_file) sw("mmproj_file", prefs.mmproj_file);
      restoreFromWidgets();
      render();   // re-render with restored prompt so refine row + filmstrip appear and floor re-measures
    }, 100);
    function getLinkedVal(inputName, fallback){
      const inp=node.inputs?.find(i=>i.name===inputName);
      if(inp?.link==null) return gw(inputName)?.value ?? fallback;

      // Walk the link chain — handles converter nodes (IntToFloat etc) transparently
      function resolveLink(linkId, depth){
        if(!linkId||depth>8)return null;
        const link=app.graph?.links?.[linkId];
        if(!link)return null;
        const src=app.graph?.getNodeById(link.origin_id);
        if(!src)return null;

        // Try every widget on the source node — grab first valid number
        for(const w of src.widgets||[]){
          const v=w.value;
          if(v!=null&&v!==''&&!isNaN(parseFloat(v)))return parseFloat(v);
        }

        // No widget value — follow this node's own input upstream (converter nodes)
        for(const si of src.inputs||[]){
          if(si.link!=null){
            const upstream=resolveLink(si.link, depth+1);
            if(upstream!=null)return upstream;
          }
        }
        return null;
      }

      const val=resolveLink(inp.link, 0);
      return val!=null ? val : (gw(inputName)?.value ?? fallback);
    }
    function getDur(){return parseFloat(getLinkedVal("duration_s",5))||5;}
    function getFps(){return parseInt(getLinkedVal("fps",24))||24;}

    // ── V3 detection ──────────────────────────────────────────────────────
    let v3el=null;
    function getV3(){
      if(v3el)return v3el;
      let el=container.parentElement;
      while(el){
        if((el.tagName&&el.tagName.toLowerCase().includes("comfy-node"))||
           (el.classList&&el.classList.contains("comfy-node"))){v3el=el;return v3el;}
        el=el.parentElement||(el.getRootNode?el.getRootNode().host:null);
      }
      return null;
    }

    // ── Sizing (deliberately minimal — let flex + native node resize work) ──
    // The container is a flex column: chrome is fixed-height, the output box
    // (.cscroll / textarea flex:1) absorbs all slack. We do NOT measure content
    // repeatedly, observe the textarea, or auto-grow the node — every one of
    // those fought ComfyUI's legacy layout and caused the glitches. Instead:
    // measure a sensible floor ONCE, pin the container to the node height so flex
    // fills it, and let the user resize the NODE natively (corner drag) — the
    // output box flexes to follow. No observers, no races, no feedback loops.
    let _floor = 760;          // current node height floor; can grow as layout settles

    // Re-measurable: computes the natural content height and GROWS the floor to
    // fit it. Grow-only (never shrinks) so it can't feed back into a runaway, but
    // unlike a one-shot measure it can correct upward after fonts load or the
    // text-size changes — which is what caused content to spill the node box.
    function measureFloor(){
      const prev = container.style.height;
      container.style.height = "auto";
      const ta = container.querySelector("#coutput");
      const prevFlex = ta ? ta.style.flex : null;
      const prevH    = ta ? ta.style.height : null;
      if(ta){ ta.style.flex = "none"; ta.style.height = "120px"; }  // baseline box
      const h = container.scrollHeight;
      if(ta){ ta.style.flex = prevFlex || "1"; if(prevH) ta.style.height = prevH; else ta.style.removeProperty("height"); }
      container.style.height = prev;
      if(h > 200){
        const want = h + 8;
        if(want > _floor){                       // grow only
          _floor = want;
        }
        const need = nodeNeeded();
        if(node.size && node.size[1] < need){ node.setSize([node.size[0], need]); }
      }
    }

    function fitContainer(){
      // Pin the container to the node's height MINUS the widget's y-offset
      // (title/slot area in legacy litegraph) so the element ends exactly at
      // the node's bottom edge. Never writes node.size.
      const off = widgetTopOffset();
      const h = (node.size && node.size[1] ? node.size[1] : nodeNeeded()) - off - 12;
      container.style.height = Math.max(_floor - 8, h) + "px";
    }

    // ── Container ─────────────────────────────────────────────────────────
    const container=document.createElement("div");
    container.style.cssText="width:100%;box-sizing:border-box;pointer-events:auto;overflow:hidden;";

    const uiWidget=node.addDOMWidget("cinematic_ui","div",container,{serialize:false});

    // Fixed floor — never derived from node.size (that feeds back and runs away).
    // ── Legacy-frontend fix: in old-style litegraph nodes the DOM widget is
    // positioned BELOW the title + input slots (duration_s/fps/image/...), so
    // the node must be CONTENT + OFFSET tall and the element CONTENT tall —
    // otherwise the UI overhangs the node bottom by the slot-area height.
    // litegraph writes the widget's y-offset to widget.last_y every draw;
    // Nodes 2.0 clips DOM widgets itself and this reads ~0 there, so the
    // correction self-gates per frontend.
    function widgetTopOffset(){
      const y = (uiWidget.last_y!=null ? uiWidget.last_y : (uiWidget.y!=null ? uiWidget.y : 0));
      return (typeof y==="number" && y>0 && y<400) ? y : 0;
    }
    function nodeNeeded(){ return _floor + widgetTopOffset() + 10; }

    uiWidget.computeSize=function(w){ return[w||360, _floor]; };          // element: content height
    node.computeSize=function(){ return[340, nodeNeeded()]; };            // node: content + slot offset

    node.onResize=function(size){
      size[0] = Math.max(size[0], 340);
      size[1] = Math.max(size[1], nodeNeeded());   // grow freely, just not below floor+offset
      fitContainer();
    };

    // One-time measure + initial fit after first paint.
    requestAnimationFrame(()=>{
      measureFloor();
      if(node.size[1] < _floor){ node.setSize([node.size[0], _floor]); }
      fitContainer();
      app.graph?.setDirtyCanvas(false, true);
    });

    // Re-measure once webfonts finish loading — fonts reflow taller and the
    // initial rAF often runs before they settle, locking in too short a floor.
    if(document.fonts && document.fonts.ready){
      document.fonts.ready.then(()=>{ measureFloor(); fitContainer(); app.graph?.setDirtyCanvas(false,true); });
    }

    // ── Render ────────────────────────────────────────────────────────────
    // v4 — theme via CSS variables. Colour changes (node colour or accent)
    // re-theme instantly through applySC() with NO re-render — safe mid-stream.
    function applySC(){
      const sc=buildSC(node.color,node.bgcolor,accent);
      const m={"--bg":sc.bg,"--panel":sc.panel,"--border":sc.border,"--input":sc.input,
               "--acc":sc.accent,"--accdim":adjustBrightness(sc.accent,-52),
               "--text":sc.text,"--muted":sc.muted,"--glow":sc.glow};
      for(const k in m)container.style.setProperty(k,m[k]);
    }

    function render(){
      applySC();
      const ff=FONTS[font]||FONTS["Syne"];
      // Text size scale: S=1.0 (default), M=1.25, L=1.5
      const TS={"S":1.0,"M":1.25,"L":1.5}[textSize]||1.0;
      const fs=v=>Math.round(v*TS*10)/10+"px";  // scaled font-size helper
      const dur=getDur(), fps=getFps(), fr=ltxF(dur,fps);
      const shotV=gw("shot_type")?.value||"LLM DECIDES";
      const dlgV=!!gw("dialogue")?.value;
      const povV=!!gw("pov")?.value;
      const intentV=intentVal;
      const loraV=loraVal;
      const modelV=gw("model_file")?.value||"None";
      const mmV=gw("mmproj_file")?.value||"None (text-only)";
      const modelOpts=gw("model_file")?.options?.values||[modelV];
      const mmOpts=gw("mmproj_file")?.options?.values||[mmV];

      // Build resolution ladder: step 0 = exact raw input dims (no rounding).
      // Ladder: upscale steps + native + downscale steps. native is king.
      // Returns {ladder, nativeIdx}. Up steps grow long side by 32 toward 1.5x;
      // down steps shrink by 32. Aspect ratio held throughout.
      function buildResLadder(baseW, baseH, maxUpscale){
        maxUpscale = maxUpscale || 1.5;
        const isPortrait = baseH > baseW;
        const longSide   = Math.max(baseW, baseH);
        const ratio      = Math.min(baseW, baseH) / longSide; // short/long
        const entryFor = (lsVal)=>{
          const lsr = Math.max(32, Math.floor(Math.round(lsVal)/32)*32);
          const ssr = Math.max(32, Math.floor(Math.round(lsr*ratio)/32)*32);
          return isPortrait ? [ssr, lsr] : [lsr, ssr];
        };
        const up=[]; let ls=longSide+32; const top=longSide*maxUpscale;
        while(ls<=top){
          const e=entryFor(ls);
          if(!up.length || up[0][0]!==e[0] || up[0][1]!==e[1]) up.unshift(e);
          ls+=32;
        }
        const native=[baseW,baseH]; const down=[]; ls=longSide-32;
        while(ls>=256){
          const e=entryFor(ls);
          const prev=down.length?down[down.length-1]:null;
          const sameNative=(e[0]===native[0]&&e[1]===native[1]);
          if((!prev||prev[0]!==e[0]||prev[1]!==e[1])&&!sameNative) down.push(e);
          ls-=32;
        }
        return {ladder: up.concat([native]).concat(down), nativeIdx: up.length};
      }

      // res_scale 1.0 -> native; >1.0 walks up (upscale); <1.0 walks down.
      function pickStep(len, nativeIdx, rs){
        let idx;
        if(rs>=1.0){ const frac=Math.min(1.0,(rs-1.0)/0.5); idx=nativeIdx-Math.round(frac*nativeIdx); }
        else { const downSteps=(len-1)-nativeIdx; const frac=Math.min(1.0,(1.0-rs)/0.9); idx=nativeIdx+Math.round(frac*downSteps); }
        return Math.max(0, Math.min(idx, len-1));
      }

      // I2V ladder from uploaded image — native is king, slider up=upscale
      const i2vR = imgW ? buildResLadder(imgW, imgH) : {ladder:[[512,512]], nativeIdx:0};
      const i2vLadder = i2vR.ladder, i2vNative = i2vR.nativeIdx;
      const i2vStep = pickStep(i2vLadder.length, i2vNative, resScale);
      const [curLtxW, curLtxH] = i2vLadder[i2vStep] || [512,512];

      // T2V ladder from orientation seed — fixed aspect ratio per orientation
      const T2V_SEEDS={"Portrait 9:16  (1088×1920)":[1088,1920],"Landscape 16:9 (1920×1088)":[1920,1088],"Square 1:1     (1024×1024)":[1024,1024]};
      const [seedW,seedH]=T2V_SEEDS[t2vOrientation]||[1088,1920];
      const t2vR = buildResLadder(seedW, seedH);
      const t2vLadder = t2vR.ladder, t2vNative = t2vR.nativeIdx;
      const t2vStep = pickStep(t2vLadder.length, t2vNative, resScale);
      const [t2vLtxW,t2vLtxH] = t2vLadder[t2vStep] || [512,512];

      // Expose current ladders for oninput handler (avoids recalculating independently)
      render._i2vLadder = i2vLadder;
      render._t2vLadder = t2vLadder;
      render._i2vNative = i2vNative;
      render._t2vNative = t2vNative;

      container.innerHTML=`
<style>
/* ════ CINEMATIC PROMPT LD — v4 SLATE SKIN ════
   All colours come from CSS variables set by applySC() — node colour
   changes re-theme INSTANTLY without re-render, even mid-stream. */
.c{font-family:${ff};background:var(--bg);color:var(--text);overflow:hidden;display:flex;flex-direction:column;height:100%;}
/* ── Header: slate bar ── */
.ch{background:linear-gradient(180deg,var(--panel),var(--bg));border-bottom:1px solid var(--border);padding:8px 11px 7px;display:flex;align-items:center;justify-content:space-between;gap:6px;flex-shrink:0;}
.cbrand{display:flex;align-items:center;gap:7px;font-size:${fs(10.5)};font-weight:800;letter-spacing:.14em;text-transform:uppercase;white-space:nowrap;}
.cbrand b{color:var(--acc);}
.cslate{width:24px;height:11px;border-radius:2px;flex-shrink:0;background:repeating-linear-gradient(-45deg,var(--acc) 0 4px,transparent 4px 8px);opacity:.9;}
.cctrl{display:flex;gap:5px;align-items:center;flex-wrap:wrap;justify-content:flex-end;}
.cdot{width:9px;height:9px;border-radius:50%;cursor:pointer;border:1px solid transparent;transition:transform .12s;}
.cdot:hover{transform:scale(1.25);}
.cdot.on{border-color:var(--text);box-shadow:0 0 0 1px var(--bg);}
.cszbtn{background:none;border:1px solid var(--border);color:var(--muted);border-radius:5px;font-family:${ff};font-size:${fs(7.5)};font-weight:700;width:17px;height:17px;padding:0;cursor:pointer;line-height:1;}
.cszbtn.on{background:var(--acc);border-color:var(--acc);color:var(--bg);}
.cfsel{background:var(--input);border:1px solid var(--border);border-radius:6px;color:var(--muted);font-family:${ff};font-size:${fs(8)};padding:2px 4px;outline:none;max-width:86px;}
/* ── Progress strip / rec line ── */
.cprog{height:2px;flex-shrink:0;background:var(--border);position:relative;overflow:hidden;}
.cprog::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,var(--acc),transparent);opacity:.3;}
.cprog.on::after{opacity:1;width:38%;animation:cshimmer 1.1s linear infinite;}
@keyframes cshimmer{from{transform:translateX(-110%)}to{transform:translateX(380%)}}
@media (prefers-reduced-motion:reduce){.cprog.on::after{animation:none;width:100%;}}
/* ── Body ── */
.cbody{padding:9px 11px;display:flex;flex-direction:column;gap:9px;flex:1;min-height:0;overflow:hidden;}
.clbl{font-size:${fs(8)};font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin-bottom:4px;display:flex;align-items:center;gap:5px;}
.clbl::before{content:"";width:3px;height:9px;background:var(--acc);border-radius:1px;flex-shrink:0;}
.chint{font-size:${fs(7.5)};color:var(--muted);font-weight:400;letter-spacing:.02em;text-transform:none;opacity:.8;}
/* ── Mode tabs ── */
.cmodetog{display:flex;background:var(--input);border:1px solid var(--border);border-radius:9px;padding:2px;gap:2px;}
.cmodetog-btn{flex:1;background:none;border:none;border-radius:7px;color:var(--muted);font-family:${ff};font-size:${fs(9.5)};font-weight:700;letter-spacing:.1em;text-transform:uppercase;padding:6px 0;cursor:pointer;position:relative;transition:color .15s;}
.cmodetog-btn.on{background:var(--panel);color:var(--text);box-shadow:inset 0 0 0 1px var(--border),0 1px 4px rgba(0,0,0,.35);}
.cmodetog-btn.on::after{content:"";position:absolute;left:22%;right:22%;bottom:2px;height:2px;background:var(--acc);border-radius:1px;}
/* ── Viewfinder image gate ── */
.cimgbox{position:relative;background:var(--input);border:1px solid var(--border);border-radius:10px;min-height:96px;cursor:pointer;overflow:hidden;transition:border-color .15s;}
.cimgbox:hover{border-color:var(--acc);}
.cimginner{display:flex;align-items:center;justify-content:center;min-height:96px;padding:8px;}
.cimginner img{max-width:100%;max-height:148px;border-radius:5px;display:block;}
.cvf{position:absolute;width:13px;height:13px;border:0 solid var(--acc);opacity:.85;pointer-events:none;}
.cvf.tl{top:5px;left:5px;border-top-width:2px;border-left-width:2px;}
.cvf.tr{top:5px;right:5px;border-top-width:2px;border-right-width:2px;}
.cvf.bl{bottom:5px;left:5px;border-bottom-width:2px;border-left-width:2px;}
.cvf.br{bottom:5px;right:5px;border-bottom-width:2px;border-right-width:2px;}
.cempty{text-align:center;color:var(--muted);}
.cempty .ico{font-size:${fs(17)};margin-bottom:3px;opacity:.7;}
.cempty .txt{font-size:${fs(8.5)};letter-spacing:.04em;}
.cimg-clear{position:absolute;top:7px;right:7px;z-index:3;width:18px;height:18px;border-radius:50%;background:rgba(0,0,0,.55);color:#fff;display:flex;align-items:center;justify-content:center;font-size:${fs(9)};cursor:pointer;}
.cimg-clear:hover{background:#ff4466;}
.covl{position:absolute;bottom:6px;left:0;right:0;text-align:center;pointer-events:none;}
.covl span{background:rgba(0,0,0,.55);color:#ddd;font-size:${fs(7.5)};padding:2px 7px;border-radius:8px;letter-spacing:.06em;}
/* ── Scale / sliders / selects / inputs ── */
.cscalerow{display:flex;align-items:center;gap:8px;margin-top:6px;}
.cscalelbl{font-size:${fs(7.5)};font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);}
.cslider{flex:1;-webkit-appearance:none;appearance:none;height:3px;background:var(--border);border-radius:2px;outline:none;}
.cslider::-webkit-slider-thumb{-webkit-appearance:none;width:12px;height:12px;border-radius:50%;background:var(--acc);cursor:pointer;border:2px solid var(--bg);box-shadow:0 0 0 1px var(--acc);}
.cscaleval{font-size:${fs(8)};font-weight:700;color:var(--text);white-space:nowrap;letter-spacing:.03em;}
.csel,.corient{background:var(--input);border:1px solid var(--border);border-radius:9px;color:var(--text);font-family:${ff};font-size:${fs(9.5)};padding:6px 9px;outline:none;width:100%;box-sizing:border-box;-webkit-appearance:none;appearance:none;transition:border-color .15s;}
.csel:focus,.corient:focus{border-color:var(--acc);}
.corient{margin-top:5px;}
.cg2{display:grid;grid-template-columns:1fr 1fr;gap:7px;}
.cfield{min-width:0;}
.cta{background:var(--input);border:1px solid var(--border);border-radius:9px;color:var(--text);font-family:${ff};font-size:${fs(10)};line-height:1.45;padding:7px 9px;outline:none;width:100%;box-sizing:border-box;resize:vertical;transition:border-color .15s,box-shadow .15s;}
.cta:focus{border-color:var(--acc);}
textarea.cta.streaming{border-color:var(--acc);box-shadow:0 0 9px var(--glow),inset 0 0 14px rgba(0,0,0,.16);}
.cnum{background:var(--input);border:1px solid var(--border);border-radius:9px;color:var(--text);font-family:${ff};font-size:${fs(10)};padding:6px 9px;outline:none;width:100%;box-sizing:border-box;}
.cnum:focus{border-color:var(--acc);}
.crow{display:grid;grid-template-columns:1fr 1fr auto;gap:7px;align-items:end;}
.cframes{font-size:${fs(8.5)};font-weight:800;color:var(--acc);background:var(--glow);border:1px solid var(--border);border-radius:9px;padding:7px 9px;white-space:nowrap;letter-spacing:.04em;}
.cwired{font-size:${fs(7.5)};color:var(--muted);opacity:.7;margin-top:4px;font-style:italic;text-align:center;}
/* ── Output + FILMSTRIP timeline ── */
.cscroll{display:flex;flex-direction:column;gap:6px;flex:1;min-height:0;}
.coh{display:flex;align-items:center;justify-content:space-between;}
.cwc{font-size:${fs(7.5)};color:var(--muted);letter-spacing:.06em;}
.cfilm{flex-shrink:0;background:#0b0b0e;border:1px solid var(--border);border-radius:7px;padding:8px 7px;position:relative;}
.cfilm::before,.cfilm::after{content:"";position:absolute;left:7px;right:7px;height:4px;background-image:radial-gradient(circle at 2px 2px,var(--border) 1.5px,transparent 1.6px);background-size:9px 4px;opacity:.9;pointer-events:none;}
.cfilm::before{top:2px;}.cfilm::after{bottom:2px;}
.ctlbar{display:flex;gap:3px;min-height:21px;}
.ctlseg{position:relative;background:var(--input);border:1px solid var(--border);border-radius:3px;cursor:pointer;min-width:14px;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:2px 1px;overflow:hidden;transition:background .15s,border-color .15s;}
.ctlseg:hover{background:var(--acc);border-color:var(--acc);}
.ctlseg:hover .ctlt,.ctlseg:hover .ctlm{color:var(--bg);}
.ctlseg.ghost{opacity:.6;border-style:dashed;cursor:default;}
.ctlseg.ghost:hover{background:var(--input);border-color:var(--border);}
.ctlseg.ghost:hover .ctlt{color:var(--muted);}
.ctlseg.ghost:hover .ctlm{color:var(--acc);}
.ctlt{font-size:${fs(7.5)};font-weight:700;color:var(--muted);letter-spacing:.04em;white-space:nowrap;pointer-events:none;}
.ctlm{font-size:${fs(6.5)};font-weight:700;color:var(--acc);letter-spacing:.05em;text-transform:uppercase;white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis;pointer-events:none;}
.ctlempty{font-size:${fs(8)};color:var(--muted);opacity:.55;text-align:center;padding:3px 0;font-style:italic;}
.crefrow{display:flex;gap:6px;flex-shrink:0;}
.crefrow input{flex:1;min-width:0;background:var(--input);border:1px solid var(--border);border-radius:9px;color:var(--text);font-family:${ff};font-size:${fs(10)};padding:6px 9px;outline:none;transition:border-color .15s;}
.crefrow input:focus{border-color:var(--acc);}
.cbtn-ref{flex-shrink:0;background:var(--panel);color:var(--acc);border:1px solid var(--border);border-radius:9px;font-family:${ff};font-size:${fs(9)};font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:6px 11px;cursor:pointer;transition:opacity .15s,border-color .15s;}
.cbtn-ref:hover{opacity:.88;border-color:var(--acc);}
.cbtn-ref:disabled{opacity:.4;cursor:not-allowed;}
/* ── Fixed bottom ── */
.cfixed{display:flex;flex-direction:column;gap:9px;flex-shrink:0;}
.cdiv{border:none;border-top:1px dashed var(--border);margin:0;}
/* pills: 3 toggles in one row */
.cpills{display:flex;gap:6px;}
.cpill{flex:1;text-align:center;background:var(--input);border:1px solid var(--border);border-radius:9px;color:var(--muted);font-size:${fs(8.5)};font-weight:700;letter-spacing:.07em;text-transform:uppercase;padding:7px 2px;cursor:pointer;user-select:none;transition:all .15s;white-space:nowrap;overflow:hidden;}
.cpill input{display:none;}
.cpill:hover{border-color:var(--acc);color:var(--text);}
.cpill.on{background:var(--acc);border-color:var(--acc);color:var(--bg);box-shadow:0 1px 8px var(--glow);}
/* buttons */
.cactions{display:grid;grid-template-columns:1.4fr 1fr 1.2fr;gap:7px;}
.cbtn{border:none;border-radius:10px;font-family:${ff};font-size:${fs(9.5)};font-weight:800;letter-spacing:.08em;text-transform:uppercase;padding:9px 4px;cursor:pointer;transition:filter .15s,opacity .15s;white-space:nowrap;}
.cbtn:hover{filter:brightness(1.12);}
.cbtn:disabled{opacity:.45;cursor:not-allowed;}
.cbtn-gen{background:linear-gradient(135deg,var(--acc),var(--accdim));color:var(--bg);box-shadow:0 2px 12px var(--glow);}
.cbtn-gen.stop{background:#ff4466;color:#fff;box-shadow:0 2px 12px rgba(255,68,102,.35);}
.cbtn-kill{background:none;color:#ff5566;border:1px solid #66323a;}
.cbtn-kill:hover{border-color:#ff5566;}
.cbtn-ok{background:var(--panel);color:var(--text);border:1px solid var(--border);}
.cbtn-ok.on{background:#1d8a4a;border-color:#1d8a4a;color:#fff;box-shadow:0 2px 12px rgba(29,138,74,.3);}
/* status + rec dot */
.cstatrow{display:flex;align-items:center;gap:6px;justify-content:center;min-height:15px;}
.crec{width:7px;height:7px;border-radius:50%;background:var(--border);flex-shrink:0;transition:background .2s;}
.cstatrow.rec .crec{background:#ff3344;animation:crecpulse 1s ease-in-out infinite;}
@keyframes crecpulse{0%,100%{opacity:1;box-shadow:0 0 0 0 rgba(255,51,68,.5)}50%{opacity:.55;box-shadow:0 0 0 4px rgba(255,51,68,0)}}
.cstatus{font-size:${fs(8.5)};color:var(--muted);text-align:center;letter-spacing:.03em;}
.cstatus.err{color:#ff5566;}
.cstatus.warn{color:#e8b33d;}
.cstatus.ok{color:#35c071;}
</style>
<div class="c">
  <div class="ch">
    <span class="cbrand"><span class="cslate"></span>Cinematic Prompt <b>LD</b></span>
    <div class="cctrl">
      ${Object.entries(ACCENTS).map(([n,a])=>`<div class="cdot${n===accent?" on":""}" data-s="${n}" title="${n}" style="background:${a.accent}"></div>`).join("")}
      <div style="display:flex;gap:2px;align-items:center;">
        ${["S","M","L"].map(sz=>`<button class="cszbtn${textSize===sz?" on":""}" data-sz="${sz}">${sz}</button>`).join("")}
      </div>
      <select class="cfsel" id="cfsel">${Object.keys(FONTS).map(f=>`<option value="${f}"${f===font?" selected":""}>${f}</option>`).join("")}</select>
    </div>
  </div>
  <div class="cprog${generating?" on":""}" id="cprog"></div>
  <div class="cbody">

    <!-- Mode tabs -->
    <div class="cmodetog">
      <button class="cmodetog-btn${videoMode==="i2v"?" on":""}" id="cbtn-i2v">🖼 I2V</button>
      <button class="cmodetog-btn${videoMode==="t2v"?" on":""}" id="cbtn-t2v">✨ T2V</button>
    </div>

    ${videoMode==="i2v"?`
    <div>
      <div class="clbl">Reference Image</div>
      <div class="cimgbox" id="cimgbox">
        <input type="file" id="cfile" accept="image/*" style="display:none">
        <i class="cvf tl"></i><i class="cvf tr"></i><i class="cvf bl"></i><i class="cvf br"></i>
        ${imgDataUrl?`<div class="cimg-clear" id="cclear-first" title="Remove">✕</div>`:""}
        <div class="cimginner">
          ${imgDataUrl
            ?`<img src="${imgDataUrl}" alt="frame">`
            :`<div class="cempty"><div class="ico">⬆</div><div class="txt">Drop image or click to upload</div></div>`}
        </div>
        ${imgDataUrl&&imgW?`<div class="covl"><span>${imgW}×${imgH}</span></div>`:""}
      </div>
      <div class="cscalerow">
        <span class="cscalelbl">Scale</span>
        <input type="range" class="cslider" id="cscale" min="0" max="${i2vLadder.length-1}" step="1" value="${i2vStep}" data-native="${i2vNative}">
        <span class="cscaleval" id="cscaleval">${curLtxW} × ${curLtxH}${i2vStep<i2vNative?" ↑":""}</span>
      </div>
    </div>`:`
    <div>
      <div class="clbl">Orientation</div>
      <select class="corient" id="corient">
        ${["Portrait 9:16  (1088×1920)","Landscape 16:9 (1920×1088)","Square 1:1     (1024×1024)"]
          .map(o=>`<option value="${o}"${o===t2vOrientation?" selected":""}>${o}</option>`).join("")}
      </select>
      <div class="cscalerow">
        <span class="cscalelbl">Scale</span>
        <input type="range" class="cslider" id="cscale" min="0" max="${t2vLadder.length-1}" step="1" value="${t2vStep}" data-native="${t2vNative}">
        <span class="cscaleval" id="cscaleval">${t2vLtxW} × ${t2vLtxH}${t2vStep<t2vNative?" ↑":""}</span>
      </div>
    </div>`}

    <!-- Model -->
    <div>
      <div class="clbl">Model</div>
      <div class="cg2">
        <div class="cfield"><div class="clbl" style="margin-bottom:2px">GGUF</div>
          <select class="csel" id="cmodel">${modelOpts.map(o=>`<option value="${o}"${o===modelV?" selected":""}>${o}</option>`).join("")}</select>
        </div>
        <div class="cfield"><div class="clbl" style="margin-bottom:2px">mmproj</div>
          <select class="csel" id="cmmproj">${mmOpts.map(o=>`<option value="${o}"${o===mmV?" selected":""}>${o}</option>`).join("")}</select>
        </div>
      </div>
    </div>

    <!-- Intent -->
    <div>
      <div class="clbl">Intent / Direction</div>
      <textarea class="cta" id="cintent" rows="3" placeholder="What should happen in this clip...">${intentV}</textarea>
    </div>

    <!-- LoRA -->
    <div>
      <div class="clbl">LoRA Triggers</div>
      <textarea class="cta" id="clora" rows="1" placeholder="trigger_word, *verbatim*, ...">${loraV}</textarea>
    </div>

    <!-- Output + filmstrip -->
    <div class="cscroll">
      <div class="coh">
        <div class="clbl" style="margin:0">Generated Prompt</div>
        <span class="cwc" id="cwc">${wc(prompt)} words</span>
      </div>
      <div class="ctl cfilm" id="ctl">${timelineHTML(prompt,dur)}</div>
      <textarea class="cta" id="coutput" style="flex:1;min-height:120px;resize:none;" placeholder="Click Generate — the prompt streams in live. Edit before confirming.">${prompt}</textarea>
      <div class="crefrow" id="crefrow"${prompt.trim()?"":` style="display:none;"`}>
        <input id="crefine" placeholder="Refine — e.g. make beat 2 slower, more dialogue, swap the ending" spellcheck="false">
        <button class="cbtn-ref" id="cbtnref">↻ Refine</button>
      </div>
    </div>

    <!-- Fixed bottom -->
    <div class="cfixed">
    <hr class="cdiv">

    <div>
      <div class="clbl">Clip Timing</div>
      <div class="crow">
        <div class="cfield">
          <div class="clbl" style="margin-bottom:2px">Duration (s)</div>
          <input type="number" class="cnum" id="cdur" value="${dur}" min="1" max="60" step="0.5" placeholder="or wire pin ↑">
        </div>
        <div class="cfield">
          <div class="clbl" style="margin-bottom:2px">FPS</div>
          <input type="number" class="cnum" id="cfps" value="${fps}" min="1" max="60" step="1" placeholder="or wire pin ↑">
        </div>
        <div class="cframes" id="cframes">${fr} frames</div>
      </div>
      <div class="cwired">↑ duration_s + fps can be wired from upstream nodes</div>
    </div>

    <div class="cfield">
      <div class="clbl">Shot Type</div>
      <select class="csel" id="cshot">
        ${["LLM DECIDES","STATIC","CINEMATIC","INTIMATE","HANDHELD","LOCKED OFF","TRACKING","SLOW PUSH IN","PULL OUT / REVEAL","ORBIT / ARC","CRANE / JIB","ACTION CAM","DRONE / AERIAL","SURVEILLANCE","JUMPCUT"]
          .map(s=>`<option${s===shotV?" selected":""}>${s}</option>`).join("")}
      </select>
    </div>

    <!-- Toggle pills: one row -->
    <div class="cpills">
      <label class="cpill${dlgV?" on":""}" title="Dialogue / Vocals"><input type="checkbox" id="cdlg"${dlgV?" checked":""}>💬 Dialogue</label>
      <label class="cpill${povV?" on":""}" title="POV (first-person)"><input type="checkbox" id="cpov"${povV?" checked":""}>👁 POV</label>
      <label class="cpill${choreograph?" on":""}" title="Choreograph — 2-pass locked camera plan"><input type="checkbox" id="cchor"${choreograph?" checked":""}>🎯 Choreo</label>
    </div>

    <div class="cactions">
      <button class="cbtn cbtn-gen${generating?" stop":""}" id="cbtngen">${generating?"■ Stop":"⚡ Generate"}</button>
      <button class="cbtn cbtn-kill" id="cbtnkill">☠ Kill</button>
      <button class="cbtn cbtn-ok${confirmed?" on":""}" id="cbtnok">${confirmed?"✓ Armed":"◉ Confirm"}</button>
    </div>
    <div class="cstatrow${generating?" rec":""}" id="cstatrow">
      <span class="crec"></span>
      <div class="cstatus${confirmed?" ok":""}" id="cstatus">
        ${confirmed?"✓ Armed — press Run in ComfyUI.":videoMode==="t2v"?"T2V — Generate → edit → Confirm → Run.":"Upload image → Generate → edit → Confirm → Run."}
      </div>
    </div>
    </div>

  </div>
</div>`;

      bindEvents();
      // Re-fit AND re-measure after every render. measureFloor is grow-only with
      // a pinned-textarea baseline, so this converges — and it's what stops the
      // chrome spilling past the node after restore / refine-row appearance.
      requestAnimationFrame(()=>{ measureFloor(); fitContainer(); });
    }

    // ── Events ────────────────────────────────────────────────────────────
    function bindEvents(){
      // scheme: applySC only — no re-render, instant, stream-safe
      container.querySelectorAll(".cdot").forEach(d=>d.onclick=()=>{
        accent=d.dataset.s;savePrefs({accent});applySC();
        container.querySelectorAll(".cdot").forEach(x=>x.classList.toggle("on",x.dataset.s===accent));
      });
      container.querySelectorAll(".cszbtn").forEach(b=>b.onclick=()=>{if(generating)return;textSize=b.dataset.sz;savePrefs({textSize});render();requestAnimationFrame(()=>{measureFloor();fitContainer();app.graph?.setDirtyCanvas(false,true);});});
      const fsel=container.querySelector("#cfsel");
      if(fsel)fsel.onchange=()=>{if(generating)return;font=fsel.value;savePrefs({font});render();};

      // mode toggle (structure change — blocked mid-stream)
      const bi2v=container.querySelector("#cbtn-i2v");
      const bt2v=container.querySelector("#cbtn-t2v");
      if(bi2v)bi2v.onclick=()=>{if(generating)return;videoMode="i2v";savePrefs({videoMode});sw("video_mode","i2v");render();};
      if(bt2v)bt2v.onclick=()=>{if(generating)return;videoMode="t2v";savePrefs({videoMode});sw("video_mode","t2v");render();};

      // t2v orientation
      const orEl=container.querySelector("#corient");
      if(orEl)orEl.onchange=()=>{t2vOrientation=orEl.value;savePrefs({t2vOrientation});sw("t2v_orientation",orEl.value);};

      // image - first frame
      const box=container.querySelector("#cimgbox");
      const fi=container.querySelector("#cfile");
      if(box&&fi){
        box.onclick=e=>{if(!e.target.closest("img"))fi.click();};
        box.ondragover=e=>{e.preventDefault();box.style.borderColor=ACCENTS[accent]?.accent||"#888";};
        box.ondragleave=()=>{box.style.borderColor="";};
        box.ondrop=e=>{e.preventDefault();box.style.borderColor="";
          const f=e.dataTransfer?.files?.[0];if(f?.type.startsWith("image/"))handleImg(f);};
        fi.onchange=e=>{if(e.target.files?.[0])handleImg(e.target.files[0]);};
      }

      // X clear button
      const clearFirst=container.querySelector("#cclear-first");
      if(clearFirst)clearFirst.onclick=e=>{e.stopPropagation();imgDataUrl=null;imgW=0;imgH=0;nativeW=0;nativeH=0;resScale=1.0;sw("image_b64","");sw("image_filename","");sw("native_w",0);sw("native_h",0);render();};

      // scale slider — index spans the whole ladder; native sits mid-ladder.
      // left of native = upscale (res_scale>1), right = downscale (res_scale<1).
      const scaleEl=container.querySelector("#cscale");
      const scaleVal=container.querySelector("#cscaleval");
      if(scaleEl&&scaleVal){
        scaleEl.oninput=()=>{
          const idx=parseInt(scaleEl.value);
          const nativeIdx=parseInt(scaleEl.dataset.native)||0;
          const len=parseInt(scaleEl.max)+1;
          // inverse of pickStep: map ladder index back to a res_scale float
          if(idx<=nativeIdx){
            const frac = nativeIdx>0 ? (nativeIdx-idx)/nativeIdx : 0;  // 0..1
            resScale = 1.0 + frac*0.5;                                 // 1.0..1.5
          }else{
            const downSteps=(len-1)-nativeIdx;
            const frac = downSteps>0 ? (idx-nativeIdx)/downSteps : 0;   // 0..1
            resScale = 1.0 - frac*0.9;                                 // 1.0..0.1
          }
          sw("res_scale",resScale);
          const ladder = videoMode==="t2v" ? render._t2vLadder : render._i2vLadder;
          if(ladder&&ladder[idx]){
            const [bw,bh]=ladder[idx];
            const up = idx<nativeIdx ? " ↑" : (idx===nativeIdx ? " ·native" : "");
            scaleVal.textContent=`${bw} × ${bh}${up}`;
          }
        };
      }

      // model selects
      const ms=container.querySelector("#cmodel");
      const mm=container.querySelector("#cmmproj");
      if(ms)ms.onchange=()=>{ sw("model_file",ms.value);  savePrefs({model_file:ms.value}); };
      if(mm)mm.onchange=()=>{ sw("mmproj_file",mm.value); savePrefs({mmproj_file:mm.value}); };

      // intent / lora — update JS vars AND widget
      const ie=container.querySelector("#cintent");
      const le=container.querySelector("#clora");
      if(ie)ie.oninput=()=>{ intentVal=ie.value; sw("user_intent",ie.value); };
      if(le)le.oninput=()=>{ loraVal=le.value;   sw("lora_triggers",le.value); };

      // output — manual edits keep timeline, word count, refine row in sync
      const oe=container.querySelector("#coutput");
      if(oe)oe.oninput=()=>{
        prompt=oe.value;sw("confirmed_prompt",prompt);
        const wcel=container.querySelector("#cwc");
        if(wcel)wcel.textContent=`${wc(prompt)} words`;
        const tl=container.querySelector("#ctl");
        if(tl){tl.innerHTML=timelineHTML(prompt,getDur());bindTimeline();}
        refreshRefineRow();
      };

      // timing — manual inputs update widget; wired inputs override at run time
      const de=container.querySelector("#cdur");
      const fe=container.querySelector("#cfps");
      const fre=container.querySelector("#cframes");
      function updF(){
        const d=parseFloat(de?.value||5),f=parseInt(fe?.value||24);
        if(fre)fre.textContent=`${ltxF(d,f)} frames`;
        sw("duration_s",d); sw("fps",f);
      }
      if(de)de.oninput=updF;
      if(fe)fe.oninput=updF;

      // shot / dialogue / pov / choreograph — pills reflect checked state
      const pill=el=>el?.closest(".cpill")?.classList.toggle("on",el.checked);
      const sh=container.querySelector("#cshot");
      const dl=container.querySelector("#cdlg");
      const pv=container.querySelector("#cpov");
      const ch=container.querySelector("#cchor");
      if(sh)sh.onchange=()=>sw("shot_type",sh.value);
      if(dl)dl.onchange=()=>{sw("dialogue",dl.checked);pill(dl);};
      if(pv)pv.onchange=()=>{sw("pov",pv.checked);pill(pv);};
      if(ch)ch.onchange=()=>{choreograph=ch.checked;savePrefs({choreograph});pill(ch);};

      // ── STREAM ENGINE — shared by Generate and Refine ─────────────────
      async function runStream(opts){
        // Always read intent/lora fresh from DOM so edits since last render are captured
        const liveIntent = container.querySelector("#cintent")?.value||"";
        const liveLora   = container.querySelector("#clora")?.value||"";
        intentVal = liveIntent; loraVal = liveLora;
        sw("user_intent", liveIntent); sw("lora_triggers", liveLora);
        // Reset confirmed state — new generation, new prompt
        confirmed=false;
        const okBtn2=container.querySelector("#cbtnok");
        if(okBtn2){okBtn2.textContent="◉ Confirm";okBtn2.classList.remove("on");}

        const genB=container.querySelector("#cbtngen");
        const refB=container.querySelector("#cbtnref");
        const oe2 =container.querySelector("#coutput");
        const prog=container.querySelector("#cprog");
        const prevPrompt = prompt;

        generating=true; abortCtrl=new AbortController();
        plannedBeats=null;                 // fresh run, fresh plan
        if(genB){genB.textContent="■ Stop";genB.classList.add("stop");}
        if(refB)refB.disabled=true;
        if(prog)prog.classList.add("on");
        container.querySelector("#cstatrow")?.classList.add("rec");
        if(oe2){oe2.classList.add("streaming");oe2.value="";}
        prompt=""; updateLiveUI("");

        const body={
          model_file:   container.querySelector("#cmodel")?.value||"None",
          mmproj_file:  container.querySelector("#cmmproj")?.value||"None (text-only)",
          shot_type:    container.querySelector("#cshot")?.value||"LLM DECIDES",
          dialogue:     container.querySelector("#cdlg")?.checked||false,
          pov:          container.querySelector("#cpov")?.checked||false,
          choreograph:  container.querySelector("#cchor")?.checked??choreograph,
          duration_s:   parseFloat(container.querySelector("#cdur")?.value||5),
          fps:          parseInt(container.querySelector("#cfps")?.value||24),
          user_intent:  liveIntent,
          lora_triggers:liveLora,
          image_b64:    imgDataUrl||"",
          video_mode:   videoMode,
        };
        if(opts.refine){ body.refine_instruction=opts.instr; body.previous_prompt=prevPrompt; }

        let text="", errMsg=null, finished=false;
        // rAF-throttled paint — deltas can arrive faster than frames
        let pending=false;
        const paint=()=>{ if(pending)return; pending=true;
          requestAnimationFrame(()=>{ pending=false; updateLiveUI(text); }); };

        try{
          setStatus("Connecting...","");
          const resp=await fetch("/cinematic_prompt_ld/generate_stream",{
            method:"POST",headers:{"Content-Type":"application/json"},
            body:JSON.stringify(body),signal:abortCtrl.signal});
          if(!resp.ok||!resp.body)throw new Error(`HTTP ${resp.status}`);
          const reader=resp.body.getReader();
          const dec=new TextDecoder();
          let buf="";
          while(true){
            const {done,value}=await reader.read();
            if(done)break;
            buf+=dec.decode(value,{stream:true});
            let i;
            while((i=buf.indexOf("\n\n"))>=0){
              const ln=buf.slice(0,i).trim(); buf=buf.slice(i+2);
              if(!ln.startsWith("data:"))continue;
              let ev; try{ev=JSON.parse(ln.slice(5));}catch{continue;}
              if(ev.type==="status")      setStatus(ev.msg,"");
              else if(ev.type==="delta"){ text+=ev.text; paint(); }
              else if(ev.type==="plan"){  plannedBeats=ev.beats||null; paint(); }   // ghost skeleton before prose
              else if(ev.type==="reset"){ text=""; paint(); }                       // lint repair restreams clean
              else if(ev.type==="lint"){  console.warn("[CinematicPromptLD] lint:",ev.violations);
                                          setStatus(`🔧 ${ev.violations.length} lint issue${ev.violations.length>1?"s":""} — auto-repairing...`,"warn"); }
              else if(ev.type==="error")  errMsg=ev.msg;
              else if(ev.type==="done")   finished=true;
            }
          }
          if(errMsg)throw new Error(errMsg);
          prompt=text.trim()||"⚠️ Empty response.";
          generating=false;                 // unlock updateLiveUI's textarea guard
          if(oe2)oe2.value=prompt;
          updateLiveUI(prompt);
          sw("confirmed_prompt",prompt); sw("image_b64",imgDataUrl||"");
          if(opts.refine){const ri=container.querySelector("#crefine");if(ri)ri.value="";}
          setStatus(finished?"✏️ Prompt ready — edit if needed, then Confirm.":"⚠ Stream ended early — review the output.","warn");
        }catch(e){
          generating=false;
          if(e.name==="AbortError"){
            // Stopped mid-stream: keep whatever arrived; fall back to the old prompt
            prompt=(text.trim())||prevPrompt;
            if(oe2)oe2.value=prompt;
            updateLiveUI(prompt);
            sw("confirmed_prompt",prompt);
            setStatus("■ Stopped — partial output kept.","warn");
          }else{
            // Failed refine must not eat the working prompt
            if(opts.refine&&prevPrompt){prompt=prevPrompt;if(oe2)oe2.value=prompt;updateLiveUI(prompt);}
            setStatus(`❌ ${e.message}`,"err");
          }
        }finally{
          generating=false; abortCtrl=null;
          if(genB){genB.textContent="⚡ Generate";genB.classList.remove("stop");genB.disabled=false;}
          if(refB)refB.disabled=false;
          if(prog)prog.classList.remove("on");
          container.querySelector("#cstatrow")?.classList.remove("rec");
          if(oe2)oe2.classList.remove("streaming");
          refreshRefineRow();
        }
      }

      // ── GENERATE / STOP ───────────────────────────────────────────────
      const genBtn=container.querySelector("#cbtngen");
      if(genBtn)genBtn.onclick=async()=>{
        if(generating){ try{abortCtrl?.abort();}catch{} return; }   // acts as Stop
        if(videoMode==="i2v" && !imgDataUrl){setStatus("Upload an image first.","err");return;}
        if((container.querySelector("#cmodel")?.value||"None")==="None"){setStatus("Select a model first.","err");return;}
        await runStream({refine:false});
      };

      // ── REFINE ────────────────────────────────────────────────────────
      const refBtn=container.querySelector("#cbtnref");
      const refInput=container.querySelector("#crefine");
      async function doRefine(){
        if(generating)return;
        const instr=refInput?.value.trim()||"";
        if(!instr){setStatus("Type a refine instruction first.","err");return;}
        if(!prompt.trim()){setStatus("Nothing to refine — Generate first.","err");return;}
        if((container.querySelector("#cmodel")?.value||"None")==="None"){setStatus("Select a model first.","err");return;}
        await runStream({refine:true,instr});
      }
      if(refBtn)refBtn.onclick=doRefine;
      if(refInput)refInput.onkeydown=e=>{ if(e.key==="Enter"){e.preventDefault();doRefine();} };
      bindTimeline();

      // ── KILL ──────────────────────────────────────────────────────────
      const killBtn=container.querySelector("#cbtnkill");
      if(killBtn)killBtn.onclick=async()=>{
        killBtn.disabled=true;killBtn.textContent="Killing...";
        try{await fetch("/cinematic_prompt_ld/kill",{method:"POST"});setStatus("LLM killed — VRAM freed.","ok");}
        catch(e){setStatus("Kill failed.","err");}
        finally{killBtn.disabled=false;killBtn.textContent="☠ Kill LLM";}
      };

      // ── CONFIRM ───────────────────────────────────────────────────────
      const okBtn=container.querySelector("#cbtnok");
      if(okBtn)okBtn.onclick=()=>{
        confirmed=!confirmed;
        if(confirmed){
          okBtn.textContent="✓ Armed"; okBtn.classList.add("on");
          sw("confirmed_prompt",prompt); sw("image_b64",imgDataUrl||""); sw("res_scale",resScale);
          setStatus("✓ Armed — press Run in ComfyUI.","ok");
        }else{
          okBtn.textContent="◉ Confirm"; okBtn.classList.remove("on");
          setStatus("Disarmed.","warn");
        }
      };
    }

    function setStatus(msg,cls=""){
      const el=container.querySelector("#cstatus");
      if(el){el.textContent=msg;el.className=`cstatus ${cls}`;}
    }

    // Compress an uploaded image to a workflow-friendly size.
    // The image stays EMBEDDED in the workflow (so it persists and reloads), but
    // we re-encode it to JPEG and cap the long side so the base64 blob is a few
    // hundred KB instead of multiple MB. That is what stops ComfyUI's autosave
    // from failing and spamming "Failed to save workflow draft". Dimensions are
    // preserved for images within the cap, so the resolution ladder is unchanged.
    const MAX_SIDE = 1280;   // I2V conditioning frames rarely need more than this
    const JPEG_Q   = 0.86;
    function compressImage(img){
      let w = img.naturalWidth, h = img.naturalHeight;
      const long = Math.max(w, h);
      if(long > MAX_SIDE){
        const s = MAX_SIDE / long;
        w = Math.round(w * s); h = Math.round(h * s);
      }
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      const ctx = c.getContext("2d");
      // Composite onto black (LTX pads with black anyway) so any transparency
      // doesn't turn into JPEG artefacts.
      ctx.fillStyle = "#000"; ctx.fillRect(0,0,w,h);
      ctx.drawImage(img, 0, 0, w, h);
      return { url: c.toDataURL("image/jpeg", JPEG_Q), w, h };
    }

    // C1 upload flow:
    //  - capture the TRUE native dimensions of the original (drives the slider)
    //  - upload the full-res original to ComfyUI's input folder (Python loads it
    //    at gen time for full-quality conditioning)
    //  - embed only a small JPEG thumbnail in the workflow (display + persistence,
    //    keeps the saved blob tiny so autosave never chokes)
    async function uploadFullRes(file){
      try{
        const fd=new FormData();
        fd.append("image", file, file.name || "cld_input.png");
        fd.append("overwrite", "true");
        const resp=await fetch("/upload/image",{method:"POST",body:fd});
        if(!resp.ok) return null;
        const j=await resp.json();
        // ComfyUI returns {name, subfolder, type}
        return j && j.name ? { name:j.name, subfolder:j.subfolder||"" } : null;
      }catch(err){ return null; }
    }

    function handleImg(file){
      const r=new FileReader();
      r.onload=async e=>{
        const dataUrl=e.target.result;
        const tmp=new Image();
        tmp.onload=async()=>{
          // TRUE native dims — these drive the slider/ladder, to the exact pixel.
          const trueW=tmp.naturalWidth, trueH=tmp.naturalHeight;
          nativeW=trueW; nativeH=trueH;

          // Small thumbnail for display + workflow persistence (low-q, capped).
          let thumb;
          try { thumb = compressImage(tmp); }
          catch(err){ thumb = { url: dataUrl, w: trueW, h: trueH }; }
          imgDataUrl=thumb.url;
          // imgW/imgH now reflect TRUE native (NOT the thumbnail), so slider is honest.
          imgW=trueW; imgH=trueH; resScale=1.0;

          // Persist thumbnail + native dims in widgets (survive reload).
          sw("image_b64", imgDataUrl);
          sw("native_w", trueW);
          sw("native_h", trueH);

          // Upload full-res original to disk; store filename for Python to load.
          setStatus("Uploading full-res image...","");
          const up=await uploadFullRes(file);
          if(up){
            const ref = up.subfolder ? `${up.subfolder}/${up.name}` : up.name;
            sw("image_filename", ref);
            setStatus(`Loaded ${trueW}×${trueH} (native)`,"ok");
          }else{
            // Upload failed — fall back to embedded thumbnail as the conditioning
            // image so the node still works, just at thumbnail res.
            sw("image_filename", "");
            setStatus("Upload failed — using preview res. Check ComfyUI /upload/image.","err");
          }
          render();
        };
        tmp.src=dataUrl;
      };
      r.readAsDataURL(file);
    }

    // Poll wired inputs — updates UI when duration_s/fps are wired from upstream
    // Also re-render when node colour changes (user picks a new colour in ComfyUI)
    let lastDur=getDur(), lastFps=getFps();
    let lastNodeColor=node.color, lastNodeBgColor=node.bgcolor;
    const syncInterval=setInterval(()=>{
      const nc=node.color, nb=node.bgcolor;
      if(nc!==lastNodeColor || nb!==lastNodeBgColor){
        lastNodeColor=nc; lastNodeBgColor=nb;
        applySC();                       // instant re-theme — no re-render, safe mid-stream
      }
      if(generating) return;             // don't poke inputs while streaming
      const d=getDur(), f=getFps();
      if(d!==lastDur||f!==lastFps){
        lastDur=d; lastFps=f;
        const de=container.querySelector("#cdur");
        const fe=container.querySelector("#cfps");
        const fre=container.querySelector("#cframes");
        if(de)de.value=d;
        if(fe)fe.value=f;
        if(fre)fre.textContent=`${ltxF(d,f)} frames`;
      }
    },500);

    // ── Initial render + size snap ────────────────────────────────────────
    render();

    node.onRemoved=function(){
      if(syncInterval) clearInterval(syncInterval);
      try{abortCtrl?.abort();}catch{}   // node deleted mid-stream → cancel generation
    };

    // Staggered re-measures — fonts, images, and restore land at different times.
    [250,600,1200].forEach(t=>setTimeout(()=>{ measureFloor(); fitContainer(); app.graph?.setDirtyCanvas(false,true); }, t));
  }
});
