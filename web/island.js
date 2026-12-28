/* A small, self-contained WebGL diorama. Coordinates in island units, Y up.
   Geometry is built once per visit. The scene and the picking targets use
   the same orthographic camera. No textures, trackers or external assets. */
window.createWindIsland = function(canvas, anchors, options) {
  "use strict";
  const gl=canvas.getContext("webgl",{alpha:true,antialias:true,premultipliedAlpha:true,powerPreference:"low-power"});
  if (!gl) return null;
  const program=gl.createProgram();
  if(!program)return null;
  function attach(type, source){
    const s=gl.createShader(type);
    if(!s){gl.deleteProgram(program);throw Error("WebGL shader unavailable");}
    gl.shaderSource(s,source);
    gl.compileShader(s);
    gl.attachShader(program,s);
    gl.deleteShader(s);
  }
  attach(gl.VERTEX_SHADER,`
    attribute vec3 point, paint;
    attribute float mode;
    uniform vec4 angle;
    uniform vec2 scale, pan;
    uniform float clock, dusk;
    varying lowp vec3 tint;
    void main(){
      vec3 p=point;
      if (mode==2.) p.y-=mod(clock*1.74+1.95*sin(floor(p.x*7.82)*23.),2.3);
      if (mode==3.) p.x+=.14*sin(clock*1.45+point.z*4.);
      if (mode==4.) p.y+=.061*sin(clock*1.2+p.x*.56);
      if (mode==5. || mode==9.) {
        if(mode==9.)p.y+=.16*sin(clock*5.6+floor((p.x+3.35)*1.31));
        float a=clock*.32;
        p.xz=mat2(cos(a),sin(a),-sin(a),cos(a))*p.xz;
        p.y+=.12*sin(clock*2.+p.z*.35);
      }
      vec3 v=vec3(dot(p.xz,angle.xy),p.y,dot(p.xz,vec2(-angle.y,angle.x)));
      vec2 up=angle.zw;
      gl_Position=vec4(vec2(v.x,dot(v.yz,vec2(up.x,-up.y)))*scale+pan,-dot(v.yz,up.yx)*.078,1.);
      vec3 evening=paint*vec3(.49,.57,.84)+vec3(.02,.04,.102);
      if(mode==1.) evening=vec3(1.,.68,.21)*(.94+.061*sin(clock*2.7+p.z*4.));
      else if(mode==6.) evening=vec3(1.,.39,.055);
      else if(mode==2.) evening=vec3(.46,.9,1.);
      else if(mode==7.) evening=paint*vec3(.83,.61,.78);
      else if(mode==8.) evening=paint*vec3(.45,.52,.73);
      tint=mix(paint,evening,dusk);
    }`);
  attach(gl.FRAGMENT_SHADER,`
    precision mediump float;
    varying lowp vec3 tint;
    void main(){gl_FragColor=vec4(tint,1.);}
  `);
  // Let the driver compile and link while the CPU builds the island. Checking
  // each shader immediately would force a round trip before any geometry work.
  gl.linkProgram(program);
  // The largest scene has over a million components. Write float32 pages
  // directly, without growing, concatenating and converting arrays of doubles.
  // Pages always contain whole vertices, with strokes uploaded after faces.
  const stride=7, bytesPerVertex=stride*Float32Array.BYTES_PER_ELEMENT;
  function vertexStream(pageSize){
    const pages=[];
    let page,offset=0,count=0;
    return {
      add(p,c,m){
        if(!page || offset===page.length){
          page=new Float32Array(stride*pageSize);pages.push(page);offset=0;
        }
        page[offset++]=p[0];page[offset++]=p[1];page[offset++]=p[2];
        page[offset++]=c[0];page[offset++]=c[1];page[offset++]=c[2];
        page[offset++]=m;count++;
      },
      get count(){return count;},
      upload(start){
        for(const part of pages){
          const data=part===page?part.subarray(0,offset):part;
          gl.bufferSubData(gl.ARRAY_BUFFER,start,data);
          start+=data.byteLength;
        }
        pages.length=0;page=null;
      }
    };
  }
  const verts=vertexStream(16384),edges=vertexStream(2048), {sin,cos,PI,hypot}=Math, turn=2*PI;
  let seed=423831;
  const rand=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
  const pick=arr=>arr[Math.floor(rand()*arr.length)];
  const clamp=(x,l,h)=>Math.min(h,Math.max(l,x));
  const rgb=(c,l=1)=>[(c>>16)*l/255,((c>>8)&255)*l/255,(c&255)*l/255];
  const stage=Number.isInteger(options.stage)?clamp(options.stage,0,5):2;
  const royal=stage>=3, skyCity=stage===5, scaleFit=skyCity ? .668 : stage===4 ? .746 : stage===0 ? .884 : 1;
  const snow=options.season==="winter", summer=options.season==="summer", autumn=options.season==="autumn";
  const bloom=snow?[0xbcd6ee,0xdeeefa,0xf9faf7,0xb4c9da]:
    summer?[0x38ab7b,0x75c363,0x479f57,0xbad863]:
    autumn?[0xfa7141,0xe04626,0xf8a434,0xf19b38]:[0xff97a4,0xffb7bb,0xf8879d,0xffbbc8];
  const ink=0x263940, tile=royal?0xffb933:0x345365, cream=0xfff0c9, wood=0x8a432d, red=0xf04b23,
    gilt=0xffbb3a, shade=0x32735b, water=0x39d2d1, foam=0xf5ffed;
  function tri(a,b,c,col,k=1,m=0){
    const clr=rgb(col,k);
    verts.add(a,clr,m);verts.add(b,clr,m);verts.add(c,clr,m);
  }
  function quad(a,b,c,d,col,k=1,m=0){
    const clr=rgb(col,k);
    verts.add(a,clr,m);verts.add(b,clr,m);verts.add(c,clr,m);
    verts.add(a,clr,m);verts.add(c,clr,m);verts.add(d,clr,m);
  }
  function line(a,b,col=ink,m=0){
    const c=rgb(col);
    edges.add(a,c,m);edges.add(b,c,m);
  }
  function ring(x,y,z,rx,rz,n,offset=0,tip=0){
    return Array.from({length:n},(_,i)=>{
      const a=i*turn/n+offset;
      return [x+rx*cos(a),y+tip*Math.abs(sin(a*2)),z+rz*sin(a)];
    });
  }
  function band(a,b,col,rim=0,m=0,intensity=1){
    for(let i=0;i<a.length;i++){
      const j=(i+1)%a.length;
      const dx=a[j][0]-a[i][0], dz=a[j][2]-a[i][2];
      const l=.84+(-.18*dz-.095*dx)/(hypot(dx,dz)||1);
      quad(a[i],a[j],b[j],b[i],col,l*intensity,m);
      if(rim) line(b[i],b[j],rim,m);
    }
  }
  function cap(pts,center,col,m=0){
    pts.forEach((p,i)=>tri(p,pts[(i+1)%pts.length],center,col,1,m));
  }
  function block(x,y,z,w,h,d,col,m=0,outline=false){
    const a=ring(x,y,z,w*.7071,d*.7071,4,PI/4);
    const b=a.map(([x,y,z])=>[x,y+h,z]);
    band(a,b,col,outline?ink:0,m);
    cap(b,[x,y+h,z],col,m);
    if(outline) for(let i=0;i<4;i++) line(a[i],b[i],ink,m);
  }
  function pillar(x,y,z,w,h,c,top=w,n=8,m=0){
    const a=ring(x,y,z,w,w,n),b=ring(x,y+h,z,top,top,n);
    band(a,b,c,0,m);
    if(top)cap(b,[x,y+h,z],c,m);
  }
  function stone(x,y,z,w,h,d,col,m=0,n=7){
    let a;
    for(let i=0;i<4;i++){
      const k=[.53,1,.82,.39][i];
      const b=ring(x,y+h*[-.86,-.12,.59,.97][i],z,w*k,d*k,n,(i%2)*.28);
      if(a)band(a,b,col,0,m,[0,.74,.99,1.13][i]);
      else cap(b,[x,y-h,z],col,m);
      a=b;
    }
    cap(a,[x,y+h,z],col,m);
  }
  function disk(x,y,z,w,d,c,n=12,m=0){cap(ring(x,y,z,w,d,n),[x,y,z],c,m);}
  function beam(a,b,r,col,m=0){
    const [x,y,z]=a, dx=b[0]-x, dy=b[1]-y,dz=b[2]-z;
    const len=hypot(dx,dy,dz)||1, f=hypot(dx,dz)||1;
    const ux=dz/f*r,uz=-dx/f*r, vx=dy/len*uz,vy=-f/len*r,vz=-dy/len*ux;
    const edge=([x,y,z])=>[[-1,-1],[1,-1],[1,1],[-1,1]].map(([i,j])=>[x+i*ux+j*vx,y+j*vy,z+i*uz+j*vz]);
    const p=edge(a),q=edge(b);
    for(let i=0;i<4;i++)quad(p[i],p[(i+1)%4],q[(i+1)%4],q[i],col,[.74,.88,1.07,.91][i],m);
    quad(...q,col,1,m);
  }
  // Tapered basalt columns, a narrow jade river and a split grassy shelf.
  const cliff=[0x676658,0x777566,0x8b8270,0xa39677,0x90937a,0x66695e];
  const beach=[0xecce91,0xead294,0xe9be83,0xc4bb7c];
  const lawn=snow?[0xa1c6ce,0xe7f7fd,0xc4d6e2,0xd4ecfa]:autumn?[0xb3aa5a,0xf1b647,0xd1873a,0xc79d51]:[0x89ba59,0x9ec663,0xaccd6b,0x87b960];
  const contour=(a)=>4.46+.16*sin(a*7)+.13*cos(a*5)+.12*sin(a*12);
  const channel=z=>-.17+.29*sin(z*1.24);
  const width=z=>.58+.23*cos(1.2*z+.93)+.11*z;
  let prev;
  for(let i=0;i<=88;i++){
    const a=i*turn/88, r=contour(a), x=cos(a)*r, z=sin(a)*r;
    const cascade=z>4 && Math.abs(x-channel(z))<1.04;
    const h=cascade?-.24:0;
    const cur=[[x,h,z],[x*1.02,h-.14,z*1.02],[x*1.005,-.54,z*1.005],
      [x*.9,-1.32-.42*rand(),z*.9],[x*.64,-2.36-.47*rand(),z*.64],[x*.28,-3.17-rand()*.46,z*.28],[0,-3.42,0]];
    if(prev){
      tri([0,h,0],prev[0],cur[0],snow?0xdcebf4:autumn?0xd3a755:0x94c05d);
      for(let j=0;j<6;j++){
        const c=j===0?pick(lawn):j===1?pick(beach):pick(cliff);
        const f=(.93-.17*cos(a)-.025*sin(a))*(1-.053*j);
        tri(prev[j],cur[j],cur[j+1],c,f);
        tri(prev[j],prev[j+1],cur[j+1],c,f*.9);
      }
      if(i%3===0)line(cur[2],cur[3],0x544e47);
    }
    prev=cur;
    if(i%2 && !cascade){
      const s=.13+rand()*.3;
      stone(x,-.55-rand()*.45,z,s,.4+rand()*.7,s,pick(cliff));
      if(rand()>.48)stone(x*.974,-.04,z*.974,s,.19,s,pick(lawn));
    }
    if(i%3===0 && !cascade)stone(.72*x,-2-rand()*.3,.72*z,.36,.45+rand()*.65,.35,pick(cliff));
  }
  for(let i=0;i<140;i++){
    const x=rand()*8-4,z=rand()*8-4;
    if(hypot(x,z)>4.08)continue;
    disk(x,.004+rand()*.005,z,.09+rand()*.22,.04+rand()*.15,pick(lawn),6);
  }
  let river;
  for(let i=0;i<=30;i++){
    const z=-.78+i*.18,w=width(z),x=channel(z);
    const row=[-1.3,-1,-.66,.72,1,1.3].map((k,j)=>[x+k*w,[.018,.05,.061,.061,.05,.018][j],z]);
    if(river)for(let k=0;k<5;k++)quad(river[k],river[k+1],row[k+1],row[k],[0xffdf9b,0x1fadab,water,0x19b2af,0xecca87][k]);
    if(i%2)for(const k of [-1,1]){
      const size=.08+rand()*.16;
      stone(x+k*w*1.13,.06,z,size,size*.77,size,pick([0x817e68,0xb4ab8e,0x627e6d]));
    }
    disk(x+(rand()-.5)*w,.073,z,.05+rand()*.18,.028,i%2?0xacf6dc:0x5ceae1,6,3);
    river=row;
  }
  const falls=channel(4.62);
  for(let j=0;j<15;j++){
    const x=falls+1.79*(j/14-.5),z=4.65-.083*x*x+rand()*.06;
    block(x,-2.59,z,.17,2.645,.17,pick([0x65e1df,0x2ec8d1,0x219fb3,0x88ecda]));
    block(x,-.23,z+.12,.021+rand()*.028,.054+rand()*.24,.025,foam,2);
    stone(x,.085,z-.034,.16,.064+rand()*.056,.15,0xb3ffef);
    stone(x,-2.53+rand()*.16,z,.258,.227,.315,0xe0fcf5,4);
  }
  // Fuji's fluted slopes and broken snow line.
  function mountain(x,y,z,s){
    const path=[];
    for(let i=0;i<32;i++){
      const a=i*PI/16,r=(1+rand()*.13)*s;
      const pt=(k,h)=>[x+k*r*cos(a),y+s*h,z+k*r*sin(a)];
      path.push([pt(2.62,-.2),pt(1.55,1.27),pt(.81+rand()*.34,2.31-rand()*.42),pt(.47,3.38+rand()*.14),pt(.33,3.37),pt(.23,3.19)]);
    }
    path.forEach((p,i)=>{
      const q=path[(i+1)%path.length],l=.92-.19*cos(i*PI/16)+.19*(rand()-.5);
      for(let j=0;j<5;j++){
        const col=[0x437677,0x507594,0xfff8e7,0xfffee9,0x7e94aa][j];
        quad(p[j],p[j+1],q[j+1],q[j],col,l);
      }
      if(i%3===2)tri(p[3],p[2],p[1].map((v,j)=>v+[0,.08,.023][j]),0xe6e8e4,l);
    });
    cap(path.map(p=>p[5]),[x,y+3.15*s,z],0x7589a0);
  }
  mountain(-.41,0,-1.78,1.06);
  // Temple buildings, turned tile eaves and ridge finials.
  function roof(x,y,z,w,d,h){
    const loop=(s,l,b)=>Array.from({length:16},(_,i)=>{
      const a=i*PI/8,u=cos(a),v=sin(a),r=s/Math.max(Math.abs(u),Math.abs(v));
      return [x+w*u*r,y+l+b*Math.pow(Math.abs(2*u*v),4),z+d*v*r];
    });
    const a=loop(1,0,.112),b=loop(1,.065,.112),c=loop(.74,h*.4,.03),e=loop(.36,h,0);
    cap(a,[x,y,z],wood);
    band(a,b,ink,ink);band(b,c,tile,0,royal?7:0,1.19);band(c,e,royal?0xe99323:snow?0xd0ece9:0x456375,0,royal?7:0,1.16);
    cap(e,[x,y+h,z],tile);
    for(let i=0;i<16;i++){
      if(i%4===2){beam(b[i],c[i],.024,0x9aa698);beam(c[i],e[i],.021,0x889e9c);}
      else line(b[i],e[i],0x283f50);
    }
  }
  function house(x,y,z,s,n){
    if(y>0&&y<.16)disk(x+.08,.02,z+.1,s*1.22,s*.95,shade);
    block(x,y,z,1.54*s,.14,1.38*s,0xb4a180,0,true);
    y+=.14;
    for(let j=0;j<n;j++){
      const h=.67*s;
      block(x,y,z,1.26*s,.09*s,1.17*s,wood,0,true);
      block(x,y+.09*s,z,1.04*s,h-.09*s,.92*s,cream,0,true);
      for(const k of [-1,1]){
        for(let i=-2;i<=2;i++){
          const r=i*.24*s;
          block(x+r,y+.12*s,z+k*.48*s,.061*s,h-.13*s,.07*s,red);
          block(x+k*.55*s,y+.1*s,z+r*.93,.064*s,h-.09*s,.05*s,red);
          if(i===2)continue;
          block(x+r+.12*s,y+.19*s,z+k*.465*s,.18*s,h*.43,.03*s,i===0&&j===0?wood:gilt,1);
          block(x+k*.521*s,y+.19*s,z+r*.93+.11*s,.03*s,h*.43,.17*s,gilt,1);
        }
        block(x,y+h-.09*s,z+k*.51*s,1.36*s,.1*s,.09*s,red);
        block(x+k*.57*s,y+h-.09*s,z,.09*s,.1*s,1.17*s,red);
        for(const k2 of [-1,1])pillar(x+.8*s*k,y+h-.127*s,z+.76*s*k2,.049*s,.13*s,gilt,.056*s,6,1);
      }
      roof(x,y+h,z,s,.89*s,.41*s);
      y+=h+.34*s;
      s*=.86;
    }
    if(n>1){
      pillar(x,y,z,.044,.9,ink,.011);
      for(let i=0;i<6;i++)pillar(x,y+.08+.098*i,z,.153-.015*i,.055,gilt,.06);
      stone(x,y+.76,z,.069,.115,.069,gilt);
    }else block(x,y,z,.8*s,.11,.14,ink);
  }
  if(stage>=2)house(2.08,.07,-.65,1.16,skyCity?5:3);
  else{
    tree(2.22,-.7,1.51,true);
    house(2.21,.05,.49,.86,1);
  }
  house(-2.67,.04,-1.15,.9,1);
  house(-2.8,.04,-2.43,.74,1);
  house(2.23,.04,-2.64,.83,1);
  // Vermilion ceremonial gate.
  function torii(x,z){
    for(let i=0;i<8;i++) block(x,.02,z-.6+i*.36,1.17-rand()*.14,.04,.32,0xeed39e);
    for(const k of [-1,1]){
      const X=x+.76*k;
      disk(X,.019,z,.48,.34,shade);
      pillar(X,.045,z,.2,.19,ink);
      pillar(X,.2,z,.126,1.86,red,.094,10,7);
      pillar(X,.22,z,.147,.31,ink);
      pillar(X,.54,z,.137,.05,gilt);
      block(X,1.91,z,.34,.14,.32,wood);
      for(const p of [-1,1]){
        pillar(X,.07,z+.39*p,.053,.73,red);
        block(X,.54,z,.095,.1,1.04,red);
      }
    }
    block(x,1.52,z,2.15,.15,.156,red,7,true);
    block(x,1.65,z,.23,.52,.14,red);
    block(x,1.65,z+.096,.26,.37,.051,gilt);
    block(x,1.69,z+.13,.2,.29,.035,ink);
    block(x,2.02,z,2.44,.14,.27,red,7);
    for(let j=-6;j<6;j++){
      const top=i=>[x+i*.25,2.225+Math.pow(i/6,4)*.17,z];
      beam(top(j),top(j+1),.103,ink);
      const cord=i=>[x+i*.125,1.27+.18*(i/6)**2,z+.06];
      beam(cord(j),cord(j+1),.022,gilt);
      if(j%2)block(x+j*.125,cord(j)[1]-.155,z+.07,.049,.15,.02,cream);
    }
  }
  torii(-2.11,1.32);
  // Arched footbridge with two balustrades.
  if(stage===0){
    for(let i=-2;i<=2;i++)stone(i*.42,.12,2.66+.13*cos(i),.22,.089,.2,0xdccfb3);
  }else for(let i=0;i<18;i++){
    const deck=(i,k,h)=>[(i-9)*.172,.15+.35*sin(PI*i/18)+h,2.66+k*.462];
    quad(deck(i,-1,0),deck(i,1,0),deck(i+1,1,0),deck(i+1,-1,0),0xd99255);
    line(deck(i,-1,0),deck(i,1,0),wood);
    for(const k of [-1,1]){
      beam(deck(i,k,-.04),deck(i+1,k,-.04),.073,red,7);
      beam(deck(i,k,.316),deck(i+1,k,.316),.047,red,7);
      if(i%3===0 || i===17){
        const [x,y,z]=deck(i===17?18:i,k,0);
        pillar(x,y,z,.045,.389,red,.045,6,7);
        pillar(x,y+.38,z,.053,.076,gilt);
      }
    }
  }
  function tree(x,z,s,pink=false){
    disk(x+.08,.024,z+.09,s*.68,s*.49,shade);
    pillar(x,.02,z,s*.117,s*.85,0x664335,.068*s);
    if(pink){
      for(let i=0;i<7;i++){
        const a=2.4*i,k=(.35+.23*rand())*s;
        const pt=[x+k*cos(a),s*(.88+.41*rand()),z+k*sin(a)];
        beam([x,.38*s,z],pt,.048*s,0x654130);
        stone(...pt,s*.515,s*.36,s*.48,pick(bloom),7);
      }
      stone(x,s*1.48,z,.54*s,.355*s,.56*s,bloom[3],7);
    } else {
      const pine=snow?0x709999:pick([0x16815e,0x146c55,0x338657,0x247356]);
      for(let i=0;i<3;i++)pillar(x,s*(.31+.31*i),z,(.52-.092*i)*s,.69*s,pine,.01,8);
    }
  }
  for(const [x,z,s] of [[-3.57,.5,1],[-1.13,-.27,.92],[3.36,1.34,1.04],[1.82,2.2,.68],[-2.93,2.59,.72],[.24,-3.53,1],[3.45,-1.62,.73]])tree(x,z,s,true);
  for(const [x,z,s] of [[-3.83,-1.21,.84],[-3.65,-.6,1.05],[-3.67,1.65,.6],[-1.77,3.33,.66],[-1.46,3.8,.39],[1.3,3.55,.76],[2.3,3.22,.48],[3.48,-.64,1.1],[3.94,.05,.88],[2.71,1.24,.67],[1.12,.69,.79],[1.01,-2.73,.94],[-1.82,-3.41,1.06],[-1.06,-3.76,.89],[1.4,-3.45,.89],[-2,.08,.58],[.72,.15,.63]])tree(x,z,s);
  for(let i=0;i<84;i++){
    const a=rand()*turn,r=3.7+rand()*.74,x=r*cos(a),z=r*sin(a);
    if(z>2 && Math.abs(x-channel(z))<1.16) continue;
    const s=.145+.23*rand();
    stone(x,.074,z,s,s*(.7+rand()),s,pick(snow||autumn?lawn:[0x469357,0x6db249,0x257f5b,0xafc55a]));
  }
  function lantern(x,z,s=1){
    pillar(x,.02,z,.076*s,.56*s,wood);
    block(x,.51*s,z,.26*s,.29*s,.26*s,0xffcf54,1,true);
    block(x,.797*s,z,.385*s,.051*s,.385*s,ink);
    pillar(x,.83*s,z,.178*s,.13*s,0x495858,0,4);
  }
  if(royal)for(const pt of [[-1.44,1.98],[-2.8,2,.81],[1.23,1.61],[2.64,2.42,.82],[3.27,-2.02],[-1.13,3.46,.64],[-2.08,-2.83]])lantern(...pt);
  // A striped beacon on the far coast, an extra device shortcut.
  pillar(1.67,.02,-3.67,.39,1.74,cream,.247);
  for(let i=0;i<2;i++) pillar(1.67,.43+i*.58,-3.67,.377-i*.05,.25,red,.36-i*.05);
  pillar(1.67,1.74,-3.67,.39,.12,ink);
  pillar(1.67,1.86,-3.67,.234,.38,gilt,.234,8,1);
  pillar(1.67,2.24,-3.67,.36,.29,red,0);
  if(royal){
    for(let j=0;j<7;j++){
      const x=-1.4+.42*j,y=1.9+.13*(j-3)**2,z=1.13;
      if(j)beam([x-.42,1.9+.13*(j-4)**2,z],[x,y,z],.018,wood);
      pillar(x,y-.08,z,.044,.08,ink);
      stone(x,y-.17,z,.089,.138,.089,0xff8c33,1);
      pillar(x,y-.39,z,.024,.1,red);
    }
  }
  // Satellite islands are separate meshes, with their own falls and suspended walkways.
  if(stage>=4){
    function islet(x,y,z,s,floors,falls){
      const shift=rand();
      const top=ring(x,y,z,s,s*.84,11,shift),r1=ring(x,y-.24*s,z,s*.96,s*.82,11,shift);
      const r2=ring(x,y-.8*s,z,s*.69,s*.63,11,shift+.18),r3=ring(x,y-1.38*s,z,s*.14,s*.14,11,shift);
      cap(top,[x,y,z],lawn[1]);band(top,r1,lawn[0]);band(r1,r2,0x8a8070);band(r2,r3,0x716955);
      for(let i=0;i<11;i++){
        const [u,,v]=top[i];
        stone(u,y-.37*s,v,.153*s,(.31+rand()*.23)*s,.154*s,cliff[i%5]);
        stone(u,y+.026*s,v,.15*s,.15*s,.159*s,lawn[i%4]);
      }
      if(floors)house(x,y+.011,z,s*.79,floors);
      else{
        pillar(x,y,z,.12*s,1.07*s,wood);
        for(let j=0;j<6;j++)stone(x+.43*s*cos(j),y+(.78+rand()*.54)*s,z+.38*s*sin(j),s*.48,s*.42,s*.47,bloom[j%4],7);
      }
      if(falls){
        for(let i=-3;i<=3;i++){
          const u=x+i*s*.081,v=z+.867*s;
          block(u,y-2.52,v,.093*s,2.57,.195,pick([0x85f2e7,0x24bdce,0x3fccd9]));
          stone(u,y-2.46,v,.269,.19,.25,0xe4fefa,4);
          block(u,y-.12,v+.109,.035,.086,.018,foam,2);
        }
      }
    }
    islet(-5.02,1.8,-.85,1.16,skyCity?3:0,true);
    islet(5.08,.85,1.42,1.08,skyCity?2:0,true);
    if(skyCity){
      islet(4.31,3.61,-2.39,1.07,2,false);
      islet(-3.15,3.28,-3.47,.87,2,false);
      islet(-5.36,-1.5,2.18,.71,1,false);
      islet(1.55,-2.21,5.06,.77,0,false);
      for(const [x,y,z] of [[-5.02,1.8,-.85],[5.08,.85,1.42]]){
        for(const k of [-1,1]){
          let a=[x,y+.28,z+k*.12];
          for(let i=1;i<=8;i++){
            const f=i/8,b=[x*(1-.38*f),y*(1-f)+.28-.27*sin(PI*f),z+k*.12];
            beam(a,b,.021,wood);a=b;
          }
        }
      }
    }
  }
  // Flying banks of mist and migrating white cranes.
  for(const [x,y,z,s] of [[-4.38,-1.14,2,.64],[3.44,-2.1,2.29,.81],[-1.35,-3.03,2.99,.58],[-4.16,1.72,-3,.61],[3.82,1,-3.3,.84],[-1.9,-2.25,-3,.92],[3.88,-1.2,-2.8,.4]]){
    for(let i=-2;i<=2;i++){
      const r=s*(.75-.18*Math.abs(i));
      stone(x+i*s*.57,y,z,r*1.6,r*.82,r*.98,0xfffbea,4,8);
    }
  }
  for(let i=0;i<3;i++){
    const x=-3+i*.76,y=4.03+sin(i*2)*.39,z=3.37+i*.39;
    for(const k of [-1,1]){
      const wing=[x+.04,y+.13,z+.28*k];
      tri([x-.16,y,z],[x+.18,y,z],wing,0xffffec,1,5);
      tri([x-.16,y,z],wing,[x+.15,y+.15,z+.44*k],ink,1,9);
    }
    tri([x-.43,y,z+.033],[x-.14,y+.03,z-.035],[x+.28,y,z],cream,1,5);
  }
  if(!gl.getProgramParameter(program,gl.LINK_STATUS)){
    const message=gl.getProgramInfoLog(program);
    gl.deleteProgram(program);
    throw Error(message||"WebGL program unavailable");
  }
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  const mesh=gl.createBuffer();
  if(!mesh){gl.deleteProgram(program);return null;}
  gl.bindBuffer(gl.ARRAY_BUFFER,mesh);
  const count=verts.count, strokes=edges.count;
  gl.bufferData(gl.ARRAY_BUFFER,(count+strokes)*bytesPerVertex,gl.STATIC_DRAW);
  verts.upload(0);edges.upload(count*bytesPerVertex);
  for(const [key,n,p] of [["point",3,0],["paint",3,12],["mode",1,24]]){
    const a=gl.getAttribLocation(program,key);
    gl.enableVertexAttribArray(a);gl.vertexAttribPointer(a,n,gl.FLOAT,false,bytesPerVertex,p);
  }
  const loc=name=>gl.getUniformLocation(program,name);
  const angle=loc("angle"),scale=loc("scale"),pan=loc("pan"),clock=loc("clock"),dusk=loc("dusk");
  let still=options.motion==="off", gentle=options.motion!=="lively";
  let externalPause=!!options.paused;
  const suspended=()=>externalPause||document.hidden;
  const pins=[
    {id:"locs",x:-2.11,y:2.43,z:1.32,center:1.28,r:.98},
    {id:"sub",x:2.08,y:stage<2?2.62:skyCity?5.13:4.33,z:-.65,center:stage<2?1.2:2.13,r:1.1},
    {id:"devs",x:1.67,y:2.56,z:-3.67,center:1.3,r:.86},
    {id:"devs",x:0,y:.84,z:2.66,center:.48,r:.78}
  ];
  const pointers=new Map();
  let yaw=-.07, remainingYaw=0, pitch=.37, dest=.37, spin=0, zoom=1, goal=1;
  let last=0,frame=0,elapsed=0,hold=0,lastMove=0;
  let night=options.night?1:0,dark=night, W=0,H=0, base=0, closed=false;
  let moved=false, down=null, targets=[], span=0, pin=null, pending=null;
  const events=new AbortController();
  const listen=(el,key,fn)=>el.addEventListener(key,fn,{signal:events.signal});
  function pause(){
    cancelAnimationFrame(frame);frame=0;last=0;spin=0;pending=null;
    pointers.clear();down=null;pin=null;
  }
  function resize(){
    if(closed)return;
    const w=canvas.clientWidth,h=canvas.clientHeight;
    // A collapsed WebView can remain visible to the document. Stop work,
    // discard any half-finished tap and force a redraw when its size returns.
    if(!w||!h){
      W=H=base=0;pause();targets=[];
      for(const button of Object.values(anchors))button.hidden=true;
      return;
    }
    if(suspended())return;
    const dpr=Math.min(2.5,window.devicePixelRatio||1,1480/Math.max(w,h));
    const pixelsWide=Math.round(w*dpr),pixelsHigh=Math.round(h*dpr);
    // A native fullscreen/safe-area event can repeat without changing the
    // canvas dimensions. Avoid clearing the GPU framebuffer on those events.
    if(W===w && H===h && canvas.width===pixelsWide && canvas.height===pixelsHigh)return;
    W=w; H=h;
    base=Math.min(W*.089,H*.045,62);
    if(canvas.width!==pixelsWide)canvas.width=pixelsWide;
    if(canvas.height!==pixelsHigh)canvas.height=pixelsHigh;
    gl.viewport(0,0,canvas.width,canvas.height);
    // Resizing clears the canvas. Draw once in this same turn.
    cancelAnimationFrame(frame);frame=0;last=0;
    paint(performance.now());
  }
  function request(){
    if(!frame && !closed && !suspended() && W>0 && H>0)frame=requestAnimationFrame(paint);
  }
  function paint(now){
    frame=0;
    if(closed||suspended()||W<=0||H<=0){last=0;return;}
    const dt=last?clamp((now-last)/1000,0,.082):0;
    last=now;elapsed+=dt;
    const approach=still?1:1-Math.exp(-13*dt);
    if(!pointers.size){
      // Integrate the easing curve over this frame so a fling travels the
      // same distance on slower WebViews and high-refresh phone displays.
      const damping=Math.exp(-4.35*dt);
      yaw+=spin*(1-damping)/4.35;
      spin*=damping;
      const step=Math.abs(remainingYaw)<.001?remainingYaw:remainingYaw*approach;
      yaw+=step;remainingYaw-=step;
      if(!gentle && elapsed>hold)yaw+=.021*Math.sin(elapsed*.43+1)*dt;
    }
    pitch+=(dest-pitch)*approach;
    zoom+=(goal-zoom)*approach;
    night+=(dark-night)*(gentle?1:1-Math.exp(-4.7*dt));
    const C=cos(yaw),S=sin(yaw),c=cos(pitch),s=sin(pitch);
    const k=base*scaleFit*zoom;
    // Leave space below the title and Telegram controls in a collapsed portrait sheet.
    const compact=H<=540 && (W<500 || W/H<1.25);
    const cy=H*(compact ? .573 : .525)+(gentle?0:sin(elapsed*.94)*base*.043);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.uniform4f(angle,C,S,c,s);
    gl.uniform2f(scale,2*k/W,2*k/H);
    gl.uniform2f(pan,0,1-2*cy/H);
    gl.uniform1f(clock,gentle?0:elapsed);
    gl.uniform1f(dusk,night);
    gl.enable(gl.POLYGON_OFFSET_FILL);gl.polygonOffset(1,2);
    gl.drawArrays(gl.TRIANGLES,0,count);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    gl.drawArrays(gl.LINES,count,strokes);
    // Space the controls far enough apart even on a short landscape screen.
    // Building taps still use the actual projected geometry.
    const markerScale=Math.max(k,24);
    const candidates=pins.map(p=>{
      const depth=p.z*C-p.x*S, side=p.x*C+p.z*S;
      return {...p,depth,X:W/2+side*markerScale,hitX:W/2+side*k,Y:cy-(p.y*c-depth*s)*k-(compact?13:21),
        hitY:cy-(p.center*c-depth*s)*k,radius:k*p.r};
    }).sort((a,b)=>b.depth-a.depth);
    targets=[];
    const active=new Set();
    for(const p of candidates){
      if(active.has(p.id)||p.depth< -1.36 || p.X<19 || p.X>W-19 || p.Y<H*.23 || p.Y>H*.775 ||
         targets.some(t=>hypot(t.X-p.X,t.Y-p.Y)<48))continue;
      const button=anchors[p.id];
      const transform="translate3d("+(p.X-22).toFixed(2)+"px,"+(p.Y-22).toFixed(2)+"px,0)";
      if(button._windTransform!==transform){button.style.transform=transform;button._windTransform=transform;}
      active.add(p.id);
      targets.push(p);
    }
    for(const [id,el] of Object.entries(anchors)){
      const hidden=!active.has(id);if(el.hidden!==hidden)el.hidden=hidden;
    }
    if(!gentle || remainingYaw || Math.abs(pitch-dest)+Math.abs(zoom-goal)>.001 || Math.abs(spin)>.001) request();
    else last=0;
  }
  function distance(){
    const [a,b]=pointers.values();
    return Math.max(10,hypot(b.x-a.x,b.y-a.y));
  }
  function start(e){
    if(e.button!==0 || pointers.size>=2 || base<=0 || suspended())return;
    pending=null;
    pin=e.target.closest("[data-route]")?.dataset.route;
    canvas.setPointerCapture(e.pointerId);
    const p={x:e.clientX,y:e.clientY};
    pointers.set(e.pointerId,p);
    if(pointers.size===2){span=distance();moved=true;pin=null;spin=0;}
    else{down=p;moved=false;}
    lastMove=e.timeStamp;
    spin=remainingYaw=0;hold=elapsed+4;
    request();
  }
  function move(e){
    const p=pointers.get(e.pointerId);
    if(!p)return;
    const x=e.clientX,y=e.clientY,dx=x-p.x,dy=y-p.y;
    pointers.set(e.pointerId,{x,y});
    if(pointers.size===2){
      const d=distance();
      goal=clamp(goal*d/span,.72,1.64);span=d;
    }else{
      if(hypot(x-down.x,y-down.y)>6)moved=true;
      if(moved){
        const shift=dx/(base*2.68*zoom);
        yaw+=shift;
        if(!gentle){
          const seconds=clamp((e.timeStamp-lastMove)/1000,1/240,.12);
          const weight=1-Math.exp(-49*seconds);
          spin=clamp(spin+(shift/seconds-spin)*weight,-4,4);
        }
        dest=clamp(dest+dy/(base*5.7),.035,1.12);
      }
    }
    lastMove=e.timeStamp;
    request();
  }
  function up(e){
    if(!pointers.delete(e.pointerId))return;
    if(down && hypot(e.clientX-down.x,e.clientY-down.y)>7)moved=true;
    if(pointers.size){
      // A pinch becoming a one-finger drag must not inherit the previous
      // pointer's origin or fling velocity, and must never turn into a tap.
      down=[...pointers.values()][0];moved=true;pin=null;spin=0;lastMove=e.timeStamp;
      hold=elapsed+4;request();return;
    }
    if(e.type!=="pointerup" || e.timeStamp-lastMove>100)spin=0;
    if(!pointers.size && !moved && e.type==="pointerup"){
      const x=e.clientX,y=e.clientY;
      const hit=targets.find(p=>hypot(x-p.hitX,(y-p.hitY)*(p.id==="sub" ? .57 : .9))<p.radius);
      if(pin || hit) pending=pin || hit.id;
      else{
        options.ripple(x,y);
        if(!gentle)spin=x>W/2?1.02:-1.02;
      }
    }
    hold=elapsed+4;
    request();
  }
  // Dismiss only on click. Removing the dialog at pointerup may retarget a
  // touchscreen's subsequent synthetic click to a control on the next tab.
  listen(canvas.parentElement,"click",e=>{
    if(suspended() || !pending || !e.detail || (e.target!==canvas && e.target!==canvas.parentElement &&
       !e.target.closest("[data-route]")))return;
    const id=pending;
    pending=null;
    options.choose(id);
  });
  for(const el of Object.values(anchors))listen(el,"pointerdown",start);
  listen(canvas,"pointerdown",start);listen(canvas,"pointermove",move);
  for(const k of ["pointerup","pointercancel","lostpointercapture"])listen(canvas,k,up);
  listen(canvas,"wheel",e=>{e.preventDefault();if(suspended())return;goal=clamp(goal-e.deltaY*.0015,.72,1.64);request();});
  function reset(){
    yaw=-.07;pitch=dest=.37;spin=remainingYaw=0;zoom=goal=1;hold=elapsed+2;request();
  }
  // Complete left/right rotation from the dialog with keyboard alternatives
  // for vertical dragging and pinch zoom. Leave browser zoom shortcuts alone.
  listen(canvas.parentElement,"keydown",e=>{
    if(suspended() || pointers.size || e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey)return;
    if(e.key==="ArrowUp" || e.key==="ArrowDown")dest=clamp(dest+(e.key==="ArrowUp"?-.12:.12),.035,1.12);
    else if(e.key==="+" || e.key==="=" || e.key==="-")goal=clamp(goal+(e.key==="-"?-.12:.12),.72,1.64);
    else if(e.key==="Home")reset();
    else return;
    e.preventDefault();spin=0;hold=elapsed+4;request();
  });
  listen(window,"resize",resize);
  // Telegram may resize the canvas's parent without a window resize event.
  const canvasObserver=window.ResizeObserver?new ResizeObserver(resize):null;
  canvasObserver?.observe(canvas);
  function syncPlayback(){
    last=0;
    if(suspended()){pause();return;}
    resize();request();
  }
  listen(document,"visibilitychange",syncPlayback);
  listen(canvas,"webglcontextlost",()=>options.lost());
  resize();
  return {
    suspend(value){if(externalPause!==!!value){externalPause=!!value;syncPlayback();}},
    setMotion(value){
      still=value==="off";gentle=value!=="lively";
      if(gentle)spin=0;last=0;request();
    },
    lighting(value){dark=value?1:0;request();},
    rotate(step){
      if(suspended() || pointers.size)return;
      spin=0;remainingYaw+=step;hold=elapsed+4;request();
    },
    reset,
    dispose(){
      if(closed)return;
      closed=true;events.abort();canvasObserver?.disconnect();
      pause();
      gl.deleteBuffer(mesh);gl.deleteProgram(program);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
  };
};
