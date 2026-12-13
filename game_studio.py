"""Project game resources and preview instrumentation for Develop."""
import base64
import hashlib
import io
import json
import mimetypes
import re
import time
import uuid
from pathlib import Path

import deskpilot as app

# Observe the game's own animation callbacks. The sampler does not run a second game loop.
HOOK = r"""<script>(()=>{
 const emit=o=>parent.postMessage({deskGame:1,...o},'*');
 const raf=window.requestAnimationFrame.bind(window);
 const contexts=new WeakMap(), get=HTMLCanvasElement.prototype.getContext;
 HTMLCanvasElement.prototype.getContext=function(kind,...args){
   const value=get.call(this,kind,...args);
   if(value)contexts.set(this,kind);
   return value
 };
 const surface=()=>[...document.querySelectorAll('canvas')].filter(c=>c.clientWidth&&c.clientHeight)
   .sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
 let ticks=[],since=performance.now(),prev=0,count=0;
 window.requestAnimationFrame=fn=>raf(t=>{
   if(t!==prev){
    if(prev)ticks.push(t-prev);
    count++;prev=t;
   }
   fn.call(window,t)
 });
 setInterval(()=>{
   const now=performance.now(),c=surface(),elapsed=now-since;
   ticks.sort((a,b)=>a-b);
   emit({type:'metrics',fps:Math.round(1000*count/elapsed),ms:ticks.length?Math.round(10*ticks[Math.ceil(.95*ticks.length)-1])/10:0,
         slow:ticks.filter(x=>x>34).length,kind:c?(contexts.get(c)||'Canvas'):'DOM',w:c?.width||0,h:c?.height||0});
   ticks=[];since=now;count=0;
 },1000);
 addEventListener('keydown',e=>{if(e.key==='Escape')emit({type:'exit'})});
 addEventListener('message',e=>{
   if(e.source!==parent||!e.data?.deskCapture)return;
   const token=e.data.deskCapture;
   raf(()=>{
    try{
     const c=surface();
     if(!c)throw Error('No visible canvas. Import a screenshot in Captures.');
     const a=document.createElement('canvas'),scale=Math.min(1,1920/Math.max(c.width,c.height));
     a.width=Math.max(1,Math.round(c.width*scale));a.height=Math.max(1,Math.round(c.height*scale));
     const ctx=a.getContext('2d');ctx.drawImage(c,0,0,a.width,a.height);
     emit({type:'shot',token,image:a.toDataURL('image/png')})
    }catch(err){emit({type:'shot',token,error:err.message})}
   })
 })
})();</script>"""

GDD = """# Game design

## Player experience
What should a player feel in the first minute?

## Core loop
Action, feedback, reward and next decision.

## Controls and accessibility
Keyboard, pointer, touch, remapping and motion options.

## World and rules
Setting, movement, collisions, scoring and failure conditions.

## Progression and balance
Levels, unlocks, difficulty and replay value.

## Art and sound
Palette, sprite sizes, animation states and audio cues.

## Technical targets
Renderer, supported devices, resolution and frame budget.

## Playtest goals
What should the next playable build prove?
"""

IMAGES={".png",".jpg",".jpeg",".webp",".gif",".bmp",".svg",".avif",".ico"}
AUDIO={".mp3",".ogg",".wav",".flac",".m4a"}
OTHER={".glb",".gltf",".obj",".fbx",".ttf",".otf",".woff",".woff2",".mp4",".webm",".aseprite",".atlas"}
CODE={".js",".html",".ts",".jsx",".tsx",".mjs",".css",".json",".py",".lua",".gd",".tscn",".tres",".cs",".xml",".gltf",".atlas",".tmx",".cpp",".rs",".yaml",".yml",".vue"}


def album(root,name):
    import project_hub as hub
    key=hashlib.sha256(str(root).encode()).hexdigest()[:20]
    return hub.store()/"playtests"/hub.profile_path(name).stem/key


def resources(root,match=None):
    import project_hub as hub
    from development import public
    rows=[]
    total=0
    truncated=False
    for path in hub.walk(root):
        if path is None:
            truncated=True
            break
        rel=path.relative_to(root).as_posix()
        if not public(Path(rel)):
            continue
        ext=path.suffix.lower()
        try:
            size=path.stat().st_size
            if match is None:
                if ext in IMAGES|AUDIO|OTHER:
                    rows.append(dict(path=rel,size=size,kind="Image" if ext in IMAGES else "Audio" if ext in AUDIO else "Other"))
            elif ext in CODE:
                if size>2000000:
                    truncated=True
                    continue
                total+=size
                if total>32000000:
                    truncated=True
                    break
                for i,line in enumerate(path.read_text("utf-8",errors="replace").splitlines(),1):
                    pos=line.replace("\\","/").lower().find(Path(match).name.lower())
                    if pos>=0:
                        rows.append(dict(path=rel,line=i,text=line[max(0,pos-60):pos+120].strip()))
                        if len(rows)>=200:
                            return dict(rows=rows,truncated=True)
        except OSError:
            truncated=True
    return dict(rows=rows,truncated=truncated)


def image_bytes(raw,thumb=False):
    from PIL import Image,ImageOps
    with Image.open(io.BytesIO(raw)) as source:
        if source.width*source.height>24000000:
            raise ValueError("Choose an image under 24 megapixels.")
        img=ImageOps.exif_transpose(source).convert("RGBA")
        img.thumbnail((320,200) if thumb else (1920,1920))
        buf=io.BytesIO()
        img.save(buf,"PNG")
        return buf.getvalue()


def encoded(raw,mime="image/png"):
    return "data:"+mime+";base64,"+base64.b64encode(raw).decode("ascii")


def dispatch(owner,action,d):
    import project_hub as hub
    from development import LOCK,public,content
    root=owner._root
    folder=album(root,owner._project)
    path=folder/"studio.json"
    if action=="assets":
        return resources(root)
    if action=="refs":
        return resources(root,d["path"])
    if action=="asset":
        file=hub.child(root,d["path"])
        if not public(file.relative_to(root)) or file.suffix.lower() not in IMAGES|AUDIO:
            raise ValueError("Select an image or audio file.")
        if file.stat().st_size>16000000:
            raise ValueError("Preview supports up to 16 MB.")
        return dict(url=encoded(file.read_bytes(),mimetypes.guess_type(file.name)[0] or "application/octet-stream"))
    if action=="design":
        return dict(content(root,"GAME_DESIGN.md",True),template=GDD)
    if action=="writeDesign":
        return owner._write(dict(path="GAME_DESIGN.md",revision=d["revision"],text=d["text"]))
    if action=="fullscreen":
        owner._win._desk_layout.fullscreen()
        return {}
    if action=="generate":
        owner._allowed("generate_local_image","write_local_file")
        prompt=d["prompt"].strip()
        if not prompt or len(prompt)>3000 or d["model"] not in ("flux","sdxl"):
            raise ValueError("Choose a generator and describe the asset in up to 3,000 characters.")
        owner._confirm("Generate a local asset?",prompt+"\n\nSave a new PNG in assets/ in "+str(root))
        result=owner._w._tool_generate_local_image(prompt,model=d["model"],width=1024,height=1024)
        prefix="OK: image generated and saved to "
        if not result.startswith(prefix):
            raise ValueError(result)
        raw=image_bytes(Path(result[len(prefix):]).read_bytes())
        owner._allowed("generate_local_image","write_local_file")
        if hub.directory(hub.read(owner._project))!=root:
            raise ValueError("Project moved. Find the image in the generator output folder.")
        dest=hub.child(root,"assets")
        dest.mkdir(exist_ok=True)
        target=dest/("generated-"+uuid.uuid4().hex[:12]+".png")
        with target.open("xb") as f:
            f.write(raw)
        return dict(path=target.relative_to(root).as_posix())
    with LOCK:
        data=json.loads(path.read_text("utf-8")) if path.exists() else dict(notes=[],shots=[],palettes=[])
        if action=="library":
            return data
        if action=="shot":
            if len(data["shots"])>=80:
                raise ValueError("Remove a capture first. This project has 80 captures.")
            value=d["image"]
            if not value.startswith("data:image/png;base64,") or len(value)>24000000:
                raise ValueError("Use a PNG under 16 MB.")
            raw=image_bytes(base64.b64decode(value.partition(",")[2],validate=True))
            uid=uuid.uuid4().hex
            folder.mkdir(parents=True,exist_ok=True)
            (folder/(uid+".png")).write_bytes(raw)
            data["shots"].insert(0,dict(id=uid,title=d["title"].strip()[:120] or "Playtest",
                 created=time.time(),summary=d.get("summary","")[:250],entry=d.get("entry","")[:300]))
        elif action in ("picture","feedback"):
            shot=next((s for s in data["shots"] if s["id"]==d["id"]),None)
            if not shot or not re.fullmatch("[0-9a-f]{32}",d["id"]):
                raise ValueError("Choose an existing capture.")
            raw=(folder/(shot["id"]+".png")).read_bytes()
            if action=="picture":
                return dict(url=encoded(image_bytes(raw,True) if d.get("thumb") else raw))
            cid=owner._linked()
            r=owner._main.attach_data("playtest.png",base64.b64encode(raw).decode(),cid)
            if r.get("error"):
                raise ValueError(r["error"])
            return owner._dispatch("draft",dict(text="Review this game screenshot for readability, visual hierarchy, controls and player feedback. Suggest concrete improvements. Distinguish visible evidence from guesses.\n"+shot["title"]+"\n"+shot["summary"]+"\n"+d.get("question","")[:3000]),owner._profile)
        elif action=="note":
            if not d["text"].strip():
                raise ValueError("Enter a playtest observation.")
            data["notes"].insert(0,dict(id=uuid.uuid4().hex,created=time.time(),text=d["text"].strip()[:6000],
                 category=d["category"][:40],shot=d.get("shot","")[:32],summary=d.get("summary","")[:250],done=False))
        elif action=="palette":
            colors=d["colors"]
            if not 1<=len(colors)<=64 or not all(re.fullmatch("#[a-fA-F0-9]{6}",v) for v in colors):
                raise ValueError("Use 1–64 hex colors.")
            data["palettes"].insert(0,dict(id=uuid.uuid4().hex,name=d["name"].strip()[:80] or "Palette",colors=colors))
        elif action in ("delete","toggle"):
            group=d["group"]
            if group not in ("shots","notes","palettes"):
                raise ValueError("Unknown collection.")
            obj=next((s for s in data[group] if s["id"]==d["id"]),None)
            if not obj or not re.fullmatch("[0-9a-f]{32}",d["id"]):
                raise ValueError("That item no longer exists.")
            if action=="toggle":
                obj["done"]=not obj.get("done")
            else:
                data[group].remove(obj)
        else:
            raise ValueError("Unknown game action.")
        folder.mkdir(parents=True,exist_ok=True)
        app._atomic_write(path,json.dumps(data,ensure_ascii=False),keep_bak=False)
        if action=="delete" and d["group"]=="shots":
            (folder/(d["id"]+".png")).unlink(missing_ok=True)
        return data

PAGE="""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title><style>
*{box-sizing:border-box}body{margin:0;background:#080f20;color:#cbdbfc;font:14px system-ui;min-height:100vh;display:grid;place-items:center}
main{width:min(96vw,150vh,960px)}header{display:flex;justify-content:space-between;align-items:center;gap:10px}
h1{font-size:19px;color:#62efd5;letter-spacing:2px}canvas{display:block;width:100%;border-radius:14px;touch-action:none;box-shadow:0 12px 50px #0007}
p{color:#aac0da}b{font-variant-numeric:tabular-nums}</style>
<main><header><h1>__TITLE__</h1><b id="hud"></b></header><canvas width="960" height="540"></canvas>
<p>__HELP__</p></main><script src="game.js"></script></html>"""

CANVAS="""const canvas=document.querySelector('canvas'), c=canvas.getContext('2d');
const hud=document.getElementById('hud');
let x,y,vy,score,hazards,over,last=0,age,best=0;
function restart(){
 x=142;y=408;vy=0;age=score=0;over=false;hazards=[790,1240,1720];
}
function jump(){
 if(over)restart();
 else if(y>=408)vy=-710;
}
addEventListener('keydown',e=>{if(e.code==='Space'){e.preventDefault();if(!e.repeat)jump()}});
canvas.onpointerdown=jump;
function disk(x,y,r,color){
 c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=color;c.fill();
}
function loop(t){
 const dt=Math.min(.033,(t-last)/1000);last=t;
 if(!over){
  age+=dt;vy+=1900*dt;y=Math.min(408,y+vy*dt);
  for(let i=0;i<hazards.length;i++){
   hazards[i]-=(300+Math.min(score*12,220))*dt;
   if(Math.abs(x-hazards[i])<32&&y>356)over=true;
   if(hazards[i]<-25){hazards[i]=Math.max(...hazards)+380+Math.random()*160;score++;best=Math.max(best,score)}
  }
 }
 const sky=c.createLinearGradient(0,0,0,540);
 sky.addColorStop(0,'#172455');sky.addColorStop(.78,'#995f92');sky.addColorStop(1,'#ffac85');
 c.fillStyle=sky;c.fillRect(0,0,960,540);
 disk(715,172,80,'#ffd7a0');
 for(let i=0;i<90;i++)disk((i*173)%960,(i*i*43)%260,1+i%3*.3,'#ffffff99');
 for(let layer=0;layer<3;layer++){
  c.fillStyle=['#423969','#292d59','#161e40'][layer];
  c.beginPath();c.moveTo(0,440);
  for(let i=0;i<980;i+=8)c.lineTo(i,286+layer*66-48*Math.sin((i+age*40*(layer+1))/87)-18*Math.sin((i+age*40*(layer+1))/29));
  c.lineTo(960,525);c.lineTo(0,525);c.fill();
 }
 c.fillStyle='#11182f';c.fillRect(0,426,960,114);
 c.fillStyle='#6ae8db';c.fillRect(0,426,960,3);
 for(const a of hazards){
  c.fillStyle='#ff855e';c.beginPath();c.moveTo(a-20,426);c.lineTo(a,370);c.lineTo(a+20,426);c.fill();
 }
 for(let i=5;i>=0;i--)disk(x-i*9,y+i*2,18-i*2,i?'#70ffeb40':'#74f5db');
 disk(x+6,y-4,4,'#112644');
 hud.textContent='GATES  '+score+'    /    BEST  '+best;
 if(over){c.fillStyle='#080f2099';c.fillRect(0,0,960,540);c.fillStyle='white';c.font='bold 34px system-ui';c.textAlign='center';c.fillText('Tap to try again',480,270)}
 requestAnimationFrame(loop)
}
restart();requestAnimationFrame(loop);
"""

WEBGL="""const canvas=document.querySelector('canvas'),gl=canvas.getContext('webgl');
if(!gl)throw Error('WebGL unavailable. Enable hardware acceleration or use the Canvas starter.');
function shader(kind,src){
 const obj=gl.createShader(kind);gl.shaderSource(obj,src);gl.compileShader(obj);
 if(!gl.getShaderParameter(obj,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(obj));
 return obj
}
const program=gl.createProgram();
gl.attachShader(program,shader(gl.VERTEX_SHADER,'attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}'));
gl.attachShader(program,shader(gl.FRAGMENT_SHADER,`precision highp float;
uniform vec2 orb; uniform float t;
void main(){
 vec2 uv=gl_FragCoord.xy/vec2(960.,540.);
 vec2 q=(uv-orb)*vec2(1.77778,1.);
 float r=length(q);
 vec3 color=mix(vec3(.02,.04,.12),vec3(.1,.16,.36),uv.y);
 float wave=sin(uv.x*14.+t)*.05+sin(uv.x*6.-t)*.09;
 color+=vec3(.28,.10,.42)*exp(-8.*abs(uv.y-.5-wave));
 color+=vec3(.1,.9,.75)*(.015/(.011+abs(r-.057)));
 color+=vec3(.25,.9,.84)*(1.-smoothstep(.032,.036,r));
 color+=vec3(.45,.3,.7)*exp(-100.*abs(r-.105-.02*sin(4.*t)));
 gl_FragColor=vec4(color,1.);
}`));
gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
gl.useProgram(program);
const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);
const p=gl.getAttribLocation(program,'p');gl.enableVertexAttribArray(p);gl.vertexAttribPointer(p,2,gl.FLOAT,false,0,0);
const orb=gl.getUniformLocation(program,'orb'),clock=gl.getUniformLocation(program,'t');
let x=.5,y=.5,score=0,start=0;
canvas.onpointerdown=e=>{
 const r=canvas.getBoundingClientRect();
 if(!start||performance.now()-start>30000){start=performance.now();score=0}
 if(Math.hypot(((e.clientX-r.left)/r.width-x)*960,(1-(e.clientY-r.top)/r.height-y)*540)<38){
  score++;x=.12+Math.random()*.76;y=.15+Math.random()*.7;
 }
};
function draw(now){
 const time=Math.max(0,30-(now-start)/1000);
 document.getElementById('hud').textContent='HITS  '+score+'  /  '+(!start?'Tap to begin':time?Math.ceil(time)+'s':'Tap to restart');
 gl.uniform2f(orb,x,y);gl.uniform1f(clock,now/1000);gl.drawArrays(gl.TRIANGLES,0,3);requestAnimationFrame(draw)
}
requestAnimationFrame(draw);
"""


def templates():
    result={}
    for kind,title,help_text,source in [
        ("Canvas","Twilight Run","Jump the crystals with Space or tap. Tap again after a collision to restart.",CANVAS),
        ("WebGL","Signal Bloom","Tap the glowing beacon as many times as possible in 30 seconds.",WEBGL)]:
        result[kind+" · "+title]=("JavaScript",kind,dict(zip(("index.html","game.js","GAME_DESIGN.md"),
            (PAGE.replace("__TITLE__",title).replace("__HELP__",help_text),source,GDD.replace("# Game design","# "+title)))),
            {"run":"python -m http.server 8000 --bind 127.0.0.1"})
    return result
