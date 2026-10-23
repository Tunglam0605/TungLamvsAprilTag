"""Isolated live-monitor frontend: plain static resources and same-origin API."""

# HTML/CSS/JS source is embedded verbatim, hence the source-format line exemption.
# ruff: noqa: E501

LIVE_PAGE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AUBOT · Live Monitor</title><link rel="stylesheet" href="/static/live.css"></head>
<body><header><h1><span class="brand">AUBOT</span> Live Monitor</h1><span class="hint">Giám sát trực tiếp · PTZ</span></header>
<main>
<section id="signin" class="panel"><h2>Đăng nhập hệ thống</h2><form id="login-form">
<label>Mã truy cập <input id="token" type="password" required autocomplete="current-password" /></label>
<button>Đăng nhập</button></form><p id="login-error" role="alert"></p></section>
<section id="dashboard" hidden><div class="toolbar panel"><div><h2>Camera trực tiếp</h2>
<span id="engine-label" class="muted">Đang kết nối…</span></div><div class="actions">
<button id="engine-toggle" hidden>Bật engine</button><button id="logout">Đăng xuất</button></div></div>
<p id="notice" role="status"></p><div id="cameras" class="camera-grid"></div></section>
</main><footer>Live Monitor hoạt động độc lập với Warehouse Vision trên cổng 8081.</footer>
<script src="/static/live.js" defer></script></body></html>"""

LIVE_STYLE = """*{box-sizing:border-box}body{margin:0;background:#101822;color:#edf2fa;font:15px system-ui,Arial,sans-serif}
header{display:flex;align-items:baseline;justify-content:space-between;gap:12px;border-bottom:1px solid #334054;padding:18px clamp(18px,4vw,50px)}
h1{margin:0;font-size:23px}h2{margin:0 0 12px;font-size:18px}.brand{color:#49d1a2}main{max-width:1600px;margin:auto;padding:22px}
.hint,.muted,footer{color:#a3b2c5;font-size:13px}.panel,.camera{background:#192636;border:1px solid #334357;border-radius:14px;padding:20px}
#signin{max-width:420px;margin:10vh auto}label{display:grid;gap:8px}input{background:#0c1520;color:white;border:1px solid #62738b;border-radius:7px;padding:12px}
button{border:1px solid #3e7785;background:#184b5c;color:white;border-radius:8px;padding:10px 15px;font-weight:650;cursor:pointer}button:hover{background:#236a7a}
button:disabled{opacity:.5;cursor:not-allowed}.toolbar{display:flex;justify-content:space-between;gap:15px;align-items:center}.actions{display:flex;gap:10px;flex-wrap:wrap}
.camera-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:18px;margin-top:16px}
.camera h3{margin:0 0 14px}.video{background:#080c13;aspect-ratio:16/9;display:grid;place-items:center;overflow:hidden;border-radius:10px}
.video img{height:100%;width:100%;object-fit:contain}.camera footer{margin:0}.ptz{display:flex;gap:14px;align-items:center;margin-top:14px}
.joystick{touch-action:none;width:124px;height:124px;position:relative;border:2px solid #567088;border-radius:100%;background:#142a3d;cursor:grab;flex-shrink:0}
.joystick:after{content:"";position:absolute;inset:15px;border:1px dashed #456177;border-radius:50%;pointer-events:none}
.stick{position:absolute;width:35px;height:35px;left:calc(50% - 17.5px);top:calc(50% - 17.5px);background:#32b5a7;border-radius:100%;pointer-events:none}
.ptz-controls{display:grid;gap:9px}.camera small{color:#9cafc5}.error{color:#ffb1b1}#notice{min-height:18px}
footer{padding:12px 20px;text-align:center}@media(max-width:520px){header{flex-wrap:wrap}.toolbar{flex-wrap:wrap}.camera-grid{grid-template-columns:1fr}}"""

LIVE_SCRIPT = """'use strict';
const $ = id => document.getElementById(id);
let admin = false, running = false, known = '';
async function api(path, payload) {
  const options = {credentials:'same-origin'};
  if (payload !== undefined) {options.method='POST';options.headers={'Content-Type':'application/json'};options.body=JSON.stringify(payload);}
  const result = await fetch(path, options);
  const data = await result.json().catch(()=>({}));
  if (!result.ok) throw new Error(data.error || ('HTTP '+result.status));
  return data;
}
function showAuth(enabled){$('signin').hidden=!enabled;$('dashboard').hidden=enabled;}
function notice(message){$('notice').textContent=message;}
$('login-form').addEventListener('submit', async event=>{
  event.preventDefault();$('login-error').textContent='';
  try {const response=await api('/api/auth/login',{token:$('token').value});admin=response.admin;showAuth(false);await refresh();}
  catch(error){$('login-error').textContent='Không đăng nhập được: '+error.message;}
});
$('logout').addEventListener('click',async()=>{await api('/api/auth/logout',{}).catch(()=>{});showAuth(true);known='';$('cameras').replaceChildren();});
$('engine-toggle').addEventListener('click',async()=>{
  $('engine-toggle').disabled=true;
  try{await api('/api/engine',{enabled:!running});await refresh();}
  catch(error){notice(error.message);}finally{$('engine-toggle').disabled=false;}
});
function createCamera(camera) {
  const article=document.createElement('article');article.className='camera';
  const name=document.createElement('h3');name.textContent=camera.label;article.append(name);
  const video=document.createElement('div');video.className='video';
  const img=document.createElement('img');img.alt='Live '+camera.label;img.dataset.id=camera.id;
  img.addEventListener('error',()=>{
    if(!running)return;
    setTimeout(()=>{
      if(running && img.isConnected){
        img.src='/api/cameras/'+encodeURIComponent(img.dataset.id)+'/stream.mjpg?t='+Date.now();
      }
    },2000);
  });
  video.append(img);article.append(video);
  const detail=document.createElement('small');detail.textContent='ID: '+camera.id;article.append(detail);
  if(camera.ptz_enabled){
    const ptz=document.createElement('div');ptz.className='ptz';
    const joy=document.createElement('div');joy.className='joystick';joy.setAttribute('role','group');joy.setAttribute('aria-label','Cần điều khiển camera');
    const stick=document.createElement('div');stick.className='stick';joy.append(stick);
    const ctr=document.createElement('div');ctr.className='ptz-controls';
    const zin=document.createElement('button');zin.textContent='Zoom +';
    const zout=document.createElement('button');zout.textContent='Zoom −';
    let holding=false,last=0;
    // Latest-wins backpressure: never queue dozens of overlapping ONVIF calls.
    // STOP replaces pending motion and is sent after the in-flight command.
    let pending=null,busy=false;
    async function pump(){
      if(busy)return;
      busy=true;
      try{
        while(pending){
          const command=pending;pending=null;
          const endpoint=command.stop?'stop':'move';
          await api('/api/cameras/'+encodeURIComponent(camera.id)+'/ptz/'+endpoint,
            command.stop?{}:command).catch(e=>notice(e.message));
        }
      }finally{busy=false;if(pending)pump();}
    }
    const move=(x,y,z=0)=>{if(!running)return;pending={pan:x,tilt:y,zoom:z};pump();};
    const stop=()=>{pending={stop:true};pump();};
    joy.addEventListener('pointerdown',e=>{holding=true;joy.setPointerCapture(e.pointerId);update(e);});
    function update(e){if(!holding)return;const r=joy.getBoundingClientRect(),dx=(e.clientX-r.left-r.width/2)/(r.width/2),dy=(r.height/2-(e.clientY-r.top))/(r.height/2),mag=Math.max(1,Math.hypot(dx,dy)),x=dx/mag,y=dy/mag;
      stick.style.transform='translate('+(x*39)+'px,'+(-y*39)+'px)';const now=performance.now();if(now-last>110){last=now;move(Math.round(x*100)/100,Math.round(y*100)/100);}}
    joy.addEventListener('pointermove',update);
    const release=()=>{if(!holding)return;holding=false;stick.style.transform='';stop();};
    joy.addEventListener('pointerup',release);joy.addEventListener('pointercancel',release);joy.addEventListener('lostpointercapture',release);
    for(const [button,direction] of [[zin,1],[zout,-1]]){
      button.addEventListener('pointerdown',e=>{button.setPointerCapture(e.pointerId);move(0,0,direction);});
      button.addEventListener('pointerup',stop);button.addEventListener('pointercancel',stop);button.addEventListener('lostpointercapture',stop);
    }
    ctr.append(zin,zout);ptz.append(joy,ctr);article.append(ptz);
  }
  return article;
}
async function refresh(){
  try{
    const [status,configuration]=await Promise.all([api('/api/status'),api('/api/cameras')]);
    const wasRunning=running;running=status.engine.state==='RUNNING';admin=status.admin;
    $('engine-label').textContent='Engine: '+status.engine.state;
    $('engine-toggle').hidden=!admin;
    $('engine-toggle').textContent=running?'Tắt engine':'Bật engine';
    const signature=configuration.cameras.map(c=>[c.id,c.label,c.ptz_enabled].join(':')).join('|');
    const changed=signature!==known;
    if(changed){known=signature;$('cameras').replaceChildren(...configuration.cameras.map(createCamera));}
    if(running!==wasRunning || changed){
      document.querySelectorAll('.video img').forEach(img=>{
        img.removeAttribute('src');
        if(running)img.src='/api/cameras/'+encodeURIComponent(img.dataset.id)+'/stream.mjpg?t='+Date.now();
      });
    }
    if(status.engine.error_code)notice('Lỗi engine: '+status.engine.error_code);
    showAuth(false);
  }catch(error){if(error.message==='Login required'){showAuth(true);return;}notice(error.message);}
}
setInterval(()=>{if(!$('dashboard').hidden)refresh();},2000);
refresh();"""
