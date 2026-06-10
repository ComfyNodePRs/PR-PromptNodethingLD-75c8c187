/**
 * CinematicPromptLD — ComfyUI Node UI (V1 + V3 compatible)
 * LoRa-Daddy toolkit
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
    let confirmed=false, generating=false;
    let prompt="", imgDataUrl=null, imgW=0, imgH=0, resScale=1.0;
    let intentVal="", loraVal="";
    let videoMode="i2v", t2vOrientation="Portrait 9:16  (1088×1920)";

    function gw(n){return node.widgets?.find(w=>w.name===n);}
    function sw(n,v){const w=gw(n);if(w)w.value=v;}
    function wc(t){return t.trim()?t.trim().split(/\s+/).length:0;}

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
        const tmp=new Image();
        tmp.onload=()=>{ imgW=tmp.naturalWidth; imgH=tmp.naturalHeight; render(); };
        tmp.src=b64;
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
          if(node.size && node.size[1] < _floor){ node.setSize([node.size[0], _floor]); }
        }
      }
    }

    function fitContainer(){
      // Pin the container to the node's current height so the flex column fills it
      // and the textarea (flex:1) absorbs the slack. Never writes node.size.
      const h = (node.size && node.size[1] ? node.size[1] : _floor) - 16;
      container.style.height = Math.max(_floor - 16, h) + "px";
    }

    // ── Container ─────────────────────────────────────────────────────────
    const container=document.createElement("div");
    container.style.cssText="width:100%;box-sizing:border-box;pointer-events:auto;overflow:hidden;";

    const uiWidget=node.addDOMWidget("cinematic_ui","div",container,{serialize:false});

    // Fixed floor — never derived from node.size (that feeds back and runs away).
    uiWidget.computeSize=function(w){ return[w||360, _floor]; };
    node.computeSize=function(){ return[340, _floor]; };

    node.onResize=function(size){
      size[0] = Math.max(size[0], 340);
      size[1] = Math.max(size[1], _floor);     // grow freely, just not below floor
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
    function render(){
      // Read live node colours — ComfyUI sets node.color (header) and node.bgcolor (body)
      const sc = buildSC(node.color, node.bgcolor, accent);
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
      // Subsequent steps reduce long side by 32, both dims rounded to nearest 32.
      // Aspect ratio maintained throughout.
      function buildResLadder(baseW, baseH){
        const isPortrait = baseH > baseW;
        const longSide   = Math.max(baseW, baseH);
        const ratio      = Math.min(baseW, baseH) / longSide; // short/long
        // Step 0: exact input, no rounding
        const ladder = [[baseW, baseH]];
        let ls = longSide - 32;
        while(ls >= 256){
          const lsr = Math.floor(Math.round(ls) / 32) * 32;
          const ssr = Math.max(32, Math.floor(Math.round(lsr * ratio) / 32) * 32);
          const entry = isPortrait ? [ssr, lsr] : [lsr, ssr];
          const prev = ladder[ladder.length-1];
          if(prev[0]!==entry[0] || prev[1]!==entry[1]){
            ladder.push(entry);
          }
          ls -= 32;
        }
        return ladder;
      }

      // I2V ladder from uploaded image — step 0 = native res
      const i2vLadder = imgW ? buildResLadder(imgW, imgH) : [[512,512]];
      const i2vStepMax = i2vLadder.length - 1;
      const i2vStep = Math.min(Math.round((1.0 - resScale) * i2vStepMax), i2vStepMax);
      const [curLtxW, curLtxH] = i2vLadder[i2vStep] || [512,512];

      // T2V ladder from orientation seed — fixed aspect ratio per orientation
      const T2V_SEEDS={"Portrait 9:16  (1088×1920)":[1088,1920],"Landscape 16:9 (1920×1088)":[1920,1088],"Square 1:1     (1024×1024)":[1024,1024]};
      const [seedW,seedH]=T2V_SEEDS[t2vOrientation]||[1088,1920];
      const t2vLadder = buildResLadder(seedW, seedH);
      const t2vStepMax = t2vLadder.length - 1;
      const t2vStep = Math.min(Math.round((1.0 - resScale) * t2vStepMax), t2vStepMax);
      const [t2vLtxW,t2vLtxH] = t2vLadder[t2vStep] || [512,512];

      // Expose current ladders for oninput handler (avoids recalculating independently)
      render._i2vLadder = i2vLadder;
      render._t2vLadder = t2vLadder;

      container.innerHTML=`
<style>
.c{font-family:${ff};background:${sc.bg};color:${sc.text};border-radius:0;overflow:hidden;display:flex;flex-direction:column;height:100%;}
.ch{background:${sc.panel};border-bottom:1px solid ${sc.border};padding:7px 11px;display:flex;align-items:center;justify-content:space-between;flex-shrink:0;}
.cbrand{font-size:${fs(9.5)};font-weight:800;letter-spacing:.2em;text-transform:uppercase;color:${sc.accent};}
.cctrl{display:flex;gap:3px;align-items:center;}
.cdot{width:9px;height:9px;border-radius:50%;cursor:pointer;border:2px solid transparent;transition:border-color .15s;flex-shrink:0;}
.cdot.on{border-color:${sc.text};}
.cfsel{background:${sc.input};border:1px solid ${sc.border};color:${sc.muted};font-size:${fs(9)};padding:2px 4px;border-radius:8px;font-family:${ff};outline:none;}
.cszbtn{background:transparent;border:1px solid ${sc.border};color:${sc.muted};font-size:${fs(8)};font-family:${ff};font-weight:700;padding:1px 5px;border-radius:6px;cursor:pointer;transition:background .15s,color .15s,border-color .15s;}
.cszbtn.on{background:${sc.accent};color:${sc.bg};border-color:${sc.accent};}
.cbody{padding:9px 11px;display:flex;flex-direction:column;gap:8px;flex:1;overflow:hidden;}
.cscroll{flex:1;display:flex;flex-direction:column;gap:8px;overflow:hidden;}
.cfixed{flex-shrink:0;display:flex;flex-direction:column;gap:8px;}
.clbl{font-size:${fs(8)};font-weight:700;letter-spacing:.18em;text-transform:uppercase;color:${sc.muted};margin-bottom:3px;}
.cimgbox{background:${sc.input};border:1.5px dashed ${sc.border};border-radius:12px;overflow:hidden;cursor:pointer;transition:border-color .2s;position:relative;}
.cimgbox:hover{border-color:${sc.accent};}
.cimg-clear{position:absolute;top:4px;right:4px;width:18px;height:18px;border-radius:50%;background:rgba(0,0,0,.7);border:1px solid ${sc.border};color:#fff;font-size:${fs(11)};line-height:18px;text-align:center;cursor:pointer;z-index:10;transition:background .15s;pointer-events:auto;}
.cimg-clear:hover{background:#ff4466;}
.cimginner{display:flex;justify-content:center;padding:4px;}
.cimginner img{display:block;max-width:40%;max-height:120px;width:auto;height:auto;border-radius:8px;object-fit:contain;}
.cempty{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:20px 0;gap:4px;}
.cempty .ico{font-size:${fs(18)};opacity:.3;}
.cempty .txt{font-size:${fs(9)};color:${sc.muted};text-align:center;line-height:1.5;}
.covl{font-size:${fs(8)};color:${sc.muted};display:flex;justify-content:center;align-items:center;gap:6px;padding:2px 4px 3px;}
.cbadge{background:${sc.accent};color:${sc.bg};font-size:${fs(7.5)};font-weight:700;padding:2px 5px;border-radius:2px;}
.cscalerow{display:flex;align-items:center;gap:7px;padding:3px 6px 6px;}
.cscalelbl{font-size:${fs(8)};color:${sc.muted};white-space:nowrap;}
.cscaleval{font-size:${fs(8)};font-weight:700;color:${sc.accent};white-space:nowrap;min-width:72px;text-align:right;}
input.cslider{flex:1;-webkit-appearance:none;appearance:none;height:3px;border-radius:2px;background:${sc.border};outline:none;cursor:pointer;}
input.cslider::-webkit-slider-thumb{-webkit-appearance:none;width:12px;height:12px;border-radius:50%;background:${sc.accent};cursor:pointer;}
input.cslider::-moz-range-thumb{width:12px;height:12px;border-radius:50%;background:${sc.accent};cursor:pointer;border:none;}
textarea.cta{width:100%;box-sizing:border-box;background:${sc.input};border:1px solid ${sc.border};border-radius:10px;color:${sc.text};font-family:${ff};font-size:${fs(11)};line-height:1.6;padding:8px 11px;resize:vertical;overflow-y:auto;outline:none;transition:border-color .15s;}
textarea.cta:focus{border-color:${sc.accent};}
select.csel,input.cnum{background:${sc.input};border:1px solid ${sc.border};border-radius:10px;color:${sc.text};font-family:${ff};font-size:${fs(11)};padding:6px 10px;outline:none;width:100%;box-sizing:border-box;}
select.csel{-webkit-appearance:none;appearance:none;}
select.csel:focus,input.cnum:focus{border-color:${sc.accent};}
.crow{display:flex;gap:6px;align-items:flex-end;}
.cfield{flex:1;display:flex;flex-direction:column;}
.cframes{background:${sc.panel};border:1px solid ${sc.border};border-radius:10px;padding:6px 9px;font-size:${fs(11)};color:${sc.accent};font-weight:700;white-space:nowrap;text-align:center;min-width:80px;}
.ctogrow{display:flex;align-items:center;justify-content:space-between;background:${sc.panel};border:1px solid ${sc.border};border-radius:10px;padding:7px 12px;}
.ctoglbl{font-size:${fs(10)};font-weight:600;}
.ctog{position:relative;width:32px;height:17px;display:inline-block;flex-shrink:0;}
.ctog input{display:none;}
.ctog-tr{position:absolute;inset:0;background:${sc.border};border-radius:17px;cursor:pointer;transition:background .2s;}
.ctog input:checked+.ctog-tr{background:${sc.accent};}
.ctog-th{position:absolute;top:2px;left:2px;width:13px;height:13px;background:#fff;border-radius:50%;transition:transform .2s;pointer-events:none;}
.ctog input:checked~.ctog-th{transform:translateX(15px);}
.cdiv{border:none;border-top:1px solid ${sc.border};}
.coh{display:flex;justify-content:space-between;align-items:center;margin-bottom:3px;}
.cwc{font-size:${fs(8)};color:${sc.muted};}
.cg2{display:grid;grid-template-columns:1fr 1fr;gap:6px;}
.cactions{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;}
.cbtn{border:none;border-radius:10px;padding:9px 6px;font-family:${ff};font-size:${fs(9.5)};font-weight:700;letter-spacing:.08em;text-transform:uppercase;cursor:pointer;transition:opacity .15s,transform .1s;}
.cbtn:hover{opacity:.85;transform:translateY(-1px);}
.cbtn:disabled{opacity:.4;cursor:not-allowed;transform:none;}
.cbtn-gen{background:${sc.accent};color:${sc.bg};box-shadow:0 2px 10px ${sc.glow};}
.cbtn-kill{background:${sc.panel};color:#ff4466;border:1px solid #ff4466;}
.cbtn-ok{background:${sc.panel};color:${sc.accent};border:1px solid ${sc.accent};}
.cbtn-ok.on{background:${sc.accent};color:${sc.bg};box-shadow:0 0 0 2px ${sc.accent},0 2px 14px ${sc.glow};}
.cstatus{font-size:${fs(8.5)};letter-spacing:.07em;color:${sc.muted};text-align:center;padding:3px 0;min-height:15px;}
.cstatus.ok{color:#4cff8a;}.cstatus.warn{color:${sc.accent};}.cstatus.err{color:#ff4466;}
.cwired{font-size:${fs(8)};color:${sc.muted};font-style:italic;text-align:center;padding:2px 0;}
.cmodetog{display:flex;background:${sc.panel};border:1px solid ${sc.border};border-radius:10px;overflow:hidden;margin-bottom:2px;}
.cmodetog-btn{flex:1;border:none;background:transparent;color:${sc.muted};font-family:${ff};font-size:${fs(9.5)};font-weight:700;letter-spacing:.1em;text-transform:uppercase;padding:6px 0;cursor:pointer;transition:background .15s,color .15s;}
.cmodetog-btn.on{background:${sc.accent};color:${sc.bg};}
.corient{background:${sc.input};border:1px solid ${sc.border};border-radius:10px;color:${sc.text};font-family:${ff};font-size:${fs(10)};padding:6px 10px;outline:none;width:100%;box-sizing:border-box;-webkit-appearance:none;appearance:none;margin-top:5px;}
</style>
<div class="c">
  <div class="ch">
    <span class="cbrand">🎬 Cinematic Prompt LD</span>
    <div class="cctrl">
      ${Object.entries(ACCENTS).map(([n,a])=>`<div class="cdot${n===accent?" on":""}" data-s="${n}" title="${n}" style="background:${a.accent}"></div>`).join("")}
      <div style="display:flex;gap:2px;align-items:center;">
        ${["S","M","L"].map(sz=>`<button class="cszbtn${textSize===sz?" on":""}" data-sz="${sz}">${sz}</button>`).join("")}
      </div>
      <select class="cfsel" id="cfsel">${Object.keys(FONTS).map(f=>`<option value="${f}"${f===font?" selected":""}>${f}</option>`).join("")}</select>
    </div>
  </div>
  <div class="cbody">

    <!-- Mode toggle -->
    <div>
      <div class="cmodetog">
        <button class="cmodetog-btn${videoMode==="i2v"?" on":""}" id="cbtn-i2v">🖼 I2V</button>
        <button class="cmodetog-btn${videoMode==="t2v"?" on":""}" id="cbtn-t2v">✨ T2V</button>
      </div>
    </div>

    <!-- I2V: single image upload -->
    ${videoMode==="i2v"?`
    <div>
      <div class="clbl">Reference Image</div>
      <div class="cimgbox" id="cimgbox">
        <input type="file" id="cfile" accept="image/*" style="display:none">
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
        <input type="range" class="cslider" id="cscale" min="0" max="${i2vStepMax}" step="1" value="${i2vStep}">
        <span class="cscaleval" id="cscaleval">${curLtxW} × ${curLtxH}</span>
      </div>
    </div>`:`
    <!-- T2V: orientation picker -->
    <div>
      <div class="clbl">Orientation</div>
      <select class="corient" id="corient">
        ${["Portrait 9:16  (1088×1920)","Landscape 16:9 (1920×1088)","Square 1:1     (1024×1024)"]
          .map(o=>`<option value="${o}"${o===t2vOrientation?" selected":""}>${o}</option>`).join("")}
      </select>
      <div class="cscalerow" style="margin-top:6px">
        <span class="cscalelbl">Scale</span>
        <input type="range" class="cslider" id="cscale" min="0" max="${t2vStepMax}" step="1" value="${t2vStep}">
        <span class="cscaleval" id="cscaleval">${t2vLtxW} × ${t2vLtxH}</span>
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

    <!-- Output — grows to fill available space -->
    <div class="cscroll">
      <div class="coh">
        <div class="clbl" style="margin:0">Generated Prompt</div>
        <span class="cwc" id="cwc">${wc(prompt)} words</span>
      </div>
      <textarea class="cta" id="coutput" style="flex:1;min-height:120px;resize:none;" placeholder="Click Generate — edit result before confirming.">${prompt}</textarea>
    </div>

    <!-- Fixed bottom — always visible -->
    <div class="cfixed">
    <hr class="cdiv">

    <!-- Timing -->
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

    <!-- Shot -->
    <div class="cfield">
      <div class="clbl">Shot Type</div>
      <select class="csel" id="cshot">
        ${["LLM DECIDES","STATIC","CINEMATIC","INTIMATE","HANDHELD","LOCKED OFF","TRACKING","SLOW PUSH IN","ACTION CAM","DRONE / AERIAL","SURVEILLANCE","JUMPCUT"]
          .map(s=>`<option${s===shotV?" selected":""}>${s}</option>`).join("")}
      </select>
    </div>

    <!-- Dialogue -->
    <div class="ctogrow">
      <span class="ctoglbl">Dialogue / Vocals</span>
      <label class="ctog">
        <input type="checkbox" id="cdlg"${dlgV?" checked":""}>
        <div class="ctog-tr"></div><div class="ctog-th"></div>
      </label>
    </div>

    <!-- POV -->
    <div class="ctogrow">
      <span class="ctoglbl">POV (first-person)</span>
      <label class="ctog">
        <input type="checkbox" id="cpov"${povV?" checked":""}>
        <div class="ctog-tr"></div><div class="ctog-th"></div>
      </label>
    </div>

    <hr class="cdiv">

    <div class="cactions">
      <button class="cbtn cbtn-gen" id="cbtngen">⚡ Generate</button>
      <button class="cbtn cbtn-kill" id="cbtnkill">☠ Kill LLM</button>
      <button class="cbtn cbtn-ok${confirmed?" on":""}" id="cbtnok">${confirmed?"✓ Armed":"◉ Confirm"}</button>
    </div>
    <div class="cstatus${confirmed?" ok":""}" id="cstatus">
      ${confirmed?"✓ Armed — press Run in ComfyUI.":videoMode==="t2v"?"T2V — Generate → edit → Confirm → Run.":"Upload image → Generate → edit → Confirm → Run."}
    </div>
    </div>

  </div>
</div>`;

      bindEvents();
      // Flex handles layout; just re-fit the container to the node height after
      // a re-render (e.g. colour change). No measurement, no observers, no races.
      requestAnimationFrame(()=>{ fitContainer(); });
    }

    // ── Events ────────────────────────────────────────────────────────────
    function bindEvents(){
      // scheme / font / text size
      container.querySelectorAll(".cdot").forEach(d=>d.onclick=()=>{accent=d.dataset.s;savePrefs({accent});render();});
      container.querySelectorAll(".cszbtn").forEach(b=>b.onclick=()=>{textSize=b.dataset.sz;savePrefs({textSize});render();requestAnimationFrame(()=>{measureFloor();fitContainer();app.graph?.setDirtyCanvas(false,true);});});
      const fsel=container.querySelector("#cfsel");
      if(fsel)fsel.onchange=()=>{font=fsel.value;savePrefs({font});render();};

      // mode toggle
      const bi2v=container.querySelector("#cbtn-i2v");
      const bt2v=container.querySelector("#cbtn-t2v");
      if(bi2v)bi2v.onclick=()=>{videoMode="i2v";savePrefs({videoMode});sw("video_mode","i2v");render();};
      if(bt2v)bt2v.onclick=()=>{videoMode="t2v";savePrefs({videoMode});sw("video_mode","t2v");render();};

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
      if(clearFirst)clearFirst.onclick=e=>{e.stopPropagation();imgDataUrl=null;imgW=0;imgH=0;resScale=1.0;sw("image_b64","");render();};

      // scale slider — step-based, ladder[0]=full res, slider right=smaller
      const scaleEl=container.querySelector("#cscale");
      const scaleVal=container.querySelector("#cscaleval");
      if(scaleEl&&scaleVal){
        scaleEl.oninput=()=>{
          const step=parseInt(scaleEl.value);
          const maxSteps=parseInt(scaleEl.max)||1;
          // Invert: step=0 → resScale=1.0 (full), step=max → resScale=0.0 (smallest)
          resScale=maxSteps>0?1.0-(step/maxSteps):1.0;
          sw("res_scale",resScale);
          // Display from the pre-built ladder — exact match to what Python will use
          const ladder = videoMode==="t2v" ? render._t2vLadder : render._i2vLadder;
          if(ladder&&ladder[step]){
            const [bw,bh]=ladder[step];
            scaleVal.textContent=`${bw} × ${bh}`;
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

      // output
      const oe=container.querySelector("#coutput");
      if(oe)oe.oninput=()=>{
        prompt=oe.value;sw("confirmed_prompt",prompt);
        const wcel=container.querySelector("#cwc");
        if(wcel)wcel.textContent=`${wc(prompt)} words`;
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

      // shot / dialogue
      const sh=container.querySelector("#cshot");
      const dl=container.querySelector("#cdlg");
      const pv=container.querySelector("#cpov");
      if(sh)sh.onchange=()=>sw("shot_type",sh.value);
      if(dl)dl.onchange=()=>sw("dialogue",dl.checked);
      if(pv)pv.onchange=()=>sw("pov",pv.checked);

      // ── GENERATE ──────────────────────────────────────────────────────
      const genBtn=container.querySelector("#cbtngen");
      if(genBtn)genBtn.onclick=async()=>{
        if(generating)return;
        if(videoMode==="i2v" && !imgDataUrl){setStatus("Upload an image first.","err");return;}
        if((container.querySelector("#cmodel")?.value||"None")==="None"){setStatus("Select a model first.","err");return;}
        // Always read intent/lora fresh from DOM so edits since last render are captured
        const liveIntent = container.querySelector("#cintent")?.value||"";
        const liveLora   = container.querySelector("#clora")?.value||"";
        intentVal = liveIntent; loraVal = liveLora;
        sw("user_intent", liveIntent); sw("lora_triggers", liveLora);
        // Reset confirmed state — new generation, new prompt
        confirmed=false;
        const okBtn2=container.querySelector("#cbtnok");
        if(okBtn2){okBtn2.textContent="◉ Confirm";okBtn2.classList.remove("on");}
        generating=true; genBtn.disabled=true; genBtn.textContent="⏳ Generating...";
        setStatus("Starting LLM...","");
        try{
          const body={
            model_file:   container.querySelector("#cmodel")?.value||"None",
            mmproj_file:  container.querySelector("#cmmproj")?.value||"None (text-only)",
            shot_type:    container.querySelector("#cshot")?.value||"LLM DECIDES",
            dialogue:     container.querySelector("#cdlg")?.checked||false,
            pov:          container.querySelector("#cpov")?.checked||false,
            duration_s:   parseFloat(container.querySelector("#cdur")?.value||5),
            fps:          parseInt(container.querySelector("#cfps")?.value||24),
            user_intent:  liveIntent,
            lora_triggers:liveLora,
            image_b64:    imgDataUrl||"",
            video_mode:   videoMode,
          };
          setStatus("Generating...","");
          const resp=await fetch("/cinematic_prompt_ld/generate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
          const data=await resp.json();
          if(data.error){setStatus(`❌ ${data.error}`,"err");}
          else{
            prompt=data.prompt||"";
            const oe2=container.querySelector("#coutput");
            if(oe2){oe2.value=prompt;const wcel=container.querySelector("#cwc");if(wcel)wcel.textContent=`${wc(prompt)} words`;}
            sw("confirmed_prompt",prompt); sw("image_b64",imgDataUrl||"");
            setStatus("✏️ Prompt ready — edit if needed, then Confirm.","warn");
          }
        }catch(e){setStatus(`❌ ${e.message}`,"err");}
        finally{generating=false;genBtn.disabled=false;genBtn.textContent="⚡ Generate";}
      };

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

    function handleImg(file){
      const r=new FileReader();
      r.onload=e=>{
        const dataUrl=e.target.result;
        const tmp=new Image();
        tmp.onload=()=>{
          // Re-encode to a compact JPEG before storing/embedding.
          let out;
          try { out = compressImage(tmp); }
          catch(err){ out = { url: dataUrl, w: tmp.naturalWidth, h: tmp.naturalHeight }; }
          imgDataUrl=out.url; imgW=out.w; imgH=out.h; resScale=1.0;
          sw("image_b64", imgDataUrl);   // store the compressed version in the widget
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
      const d=getDur(), f=getFps();
      const nc=node.color, nb=node.bgcolor;
      const colourChanged = nc!==lastNodeColor || nb!==lastNodeBgColor;
      if(d!==lastDur||f!==lastFps||colourChanged){
        lastDur=d; lastFps=f; lastNodeColor=nc; lastNodeBgColor=nb;
        if(colourChanged){ render(); return; }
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
    };

    // One-shot re-fit after fonts/images have painted.
    setTimeout(()=>{ measureFloor(); fitContainer(); app.graph?.setDirtyCanvas(false,true); }, 250);
  }
});
