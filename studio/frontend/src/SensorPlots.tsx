import { useEffect, useRef, useState } from 'react'
import type { Cloud, Row } from './sensorModel'
import { dec, num } from './sensorModel'

export function CloudCanvas({url}:{url:string}) {
  const canvas=useRef<HTMLCanvasElement>(null)
  const [cloud,setCloud]=useState<Cloud>()
  const [error,setError]=useState('')
  const [pose,setPose]=useState({yaw:0,pitch:.15,zoom:1})
  const drag=useRef<{x:number;y:number}|null>(null)
  useEffect(()=>{
    let active=true
    setCloud(undefined);setError('')
    fetch(url).then(async r=>{if(!r.ok)throw new Error('点云预览读取失败');return r.json()}).then((v:Cloud)=>{
      if(active){setCloud(v);setPose({yaw:0,pitch:v.frame==='velodyne'?-1.25:.10,zoom:1})}
    }).catch(e=>active && setError(String(e)))
    return ()=>{active=false}
  },[url])
  useEffect(()=>{
    const surface=canvas.current
    if(!surface || !cloud)return
    function paint(){
      if(!surface || !cloud)return
      const b=surface.getBoundingClientRect(),dpr=Math.min(window.devicePixelRatio||1,2)
      surface.width=Math.max(1,Math.round(b.width*dpr));surface.height=Math.max(1,Math.round(b.height*dpr))
      const ctx=surface.getContext('2d');if(!ctx)return
      ctx.scale(dpr,dpr); ctx.clearRect(0,0,b.width,b.height)
      if(!cloud.xyz.length)return
      const cy=Math.cos(pose.yaw),sy=Math.sin(pose.yaw),cp=Math.cos(pose.pitch),sp=Math.sin(pose.pitch)
      const projected=cloud.xyz.map(([x,y,z],i)=>{
        // In an optical frame Y points down. A top view of Velodyne uses a horizontal ground plane.
        const [a,b,c]=cloud.frame==='velodyne'?[x,-z,-y]:[x,y,z]
        const xx=a*cy+c*sy,zz=c*cy-a*sy
        return [xx,b*cp-zz*sp,b*sp+zz*cp,i]
      })
      const xs=projected.map(p=>p[0]),ys=projected.map(p=>p[1])
      const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys)
      const scale=Math.min(b.width*.88/Math.max(x1-x0,.00001),b.height*.86/Math.max(y1-y0,.00001))*pose.zoom
      projected.sort((a,b)=>b[2]-a[2])
      const zvalues=projected.map(p=>p[2]),zmin=Math.min(...zvalues),zmax=Math.max(...zvalues)
      for(const [x,y,z,i] of projected){
        const c=cloud.colors?.[i],t=(z-zmin)/Math.max(.00001,zmax-zmin)
        ctx.fillStyle=c?'rgb('+c.join(',')+')':'hsl('+(184+55*t)+' 63% '+(70-27*t)+'%)'
        ctx.fillRect(b.width/2+(x-(x0+x1)/2)*scale,b.height/2+(y-(y0+y1)/2)*scale,2.2,2.2)
      }
    }
    const ro=new ResizeObserver(paint);ro.observe(surface);paint();return()=>ro.disconnect()
  },[cloud,pose])
  return <div className="sensor-cloud">
    <canvas aria-label="可旋转的三维点云" ref={canvas}
     onPointerDown={e=>{drag.current={x:e.clientX,y:e.clientY};e.currentTarget.setPointerCapture(e.pointerId)}}
     onPointerMove={e=>{if(drag.current){const dx=e.clientX-drag.current.x,dy=e.clientY-drag.current.y;drag.current={x:e.clientX,y:e.clientY};setPose(p=>({...p,yaw:p.yaw+dx*.012,pitch:p.pitch+dy*.012}))}}}
     onPointerUp={()=>{drag.current=null}} onPointerCancel={()=>{drag.current=null}} />
    {error && <span role="alert">{error}</span>}
    <div className="sensor-cloud-foot"><span>{cloud?'显示 '+num(cloud.xyz.length)+' / '+num(cloud.total)+' 点 · '+(cloud.frame||'原始坐标'):'正在读取点云'}</span>
     <span><button aria-label="缩小点云" onClick={()=>setPose(p=>({...p,zoom:Math.max(.35,p.zoom/1.3)}))}>−</button>
     <button aria-label="放大点云" onClick={()=>setPose(p=>({...p,zoom:Math.min(8,p.zoom*1.3)}))}>＋</button></span></div>
  </div>
}

type Signal = 'accel'|'gyro'|'state'|'action'|'depth'
const signalNames = {accel:'加速度',gyro:'角速度',state:'状态',action:'动作',depth:'深度对齐偏差'}
const colors=['#8ec7dc','#d9ad79','#a0b788']
function signal(row:Row,key:Signal):(number|null)[] {
 if(key==='depth')return [row.depth_delta_ms]
 if(key==='accel'||key==='gyro')return row.motion[key]?.values ?? []
 return Object.values(row[key])[0] ?? []
}
export function Trace({rows,index,choose}:{rows:Row[];index:number;choose:(i:number)=>void}) {
 const keys=(Object.keys(signalNames) as Signal[]).filter(k=>rows.some(r=>signal(r,k).some(v=>v!==null)))
 const [wanted,setWanted]=useState<Signal>('accel')
 const key=keys.includes(wanted)?wanted:keys[0]
 if(!key)return <div className="sensor-nodata">当前区间缺少可绘制的数值采样</div>
 const ts=rows.map(r=>Number(BigInt(r.time_ns)-BigInt(rows[0].time_ns))/1e9)
 const lowT=Math.min(...ts),highT=Math.max(...ts),dt=highT-lowT||1
 const x=(i:number)=>8+984*(ts[i]-lowT)/dt
 const values=rows.map(r=>signal(r,key).slice(0,3))
 const v=values.flat().filter((n):n is number=>n!==null)
 const lo=Math.min(...v),hi=Math.max(...v),dv=hi-lo||1
 const y=(n:number)=>90-(n-lo)/dv*74
 const unit=key==='depth'?'ms':key==='accel'?'m/s²':key==='gyro'?'rad/s':'源值'
 const dimensions=Math.max(...values.map(a=>a.length))
 return <section className="mm-trace"><header><h3>同步采样</h3>
  <select aria-label="曲线信号" value={key} onChange={e=>setWanted(e.target.value as Signal)}>{keys.map(k=><option key={k} value={k}>{signalNames[k]}</option>)}</select>
  <div className="mm-legend">{Array.from({length:dimensions},(_,i)=><span key={i} style={{color:colors[i]}}>{(key==='gyro'||key==='accel')?['X','Y','Z'][i]:key==='depth'?'Δt':'分量 '+(i+1)}</span>)}</div><small>{unit}</small>
 </header>
 <svg viewBox="0 0 1000 109" preserveAspectRatio="none" role="img" aria-label="按采集时间绘制的已匹配采样" onClick={e=>{
   const b=e.currentTarget.getBoundingClientRect(),p=(e.clientX-b.left)/b.width*1000
   choose(ts.reduce((a,_,i)=>Math.abs(x(i)-p)<Math.abs(x(a)-p)?i:a,0))
 }}>
 {[16,53,90].map(h=><line key={h} x1={8} x2={992} y1={h} y2={h} stroke="#343e4b"/>)}
 {Array.from({length:dimensions},(_,d)=>{let previous=false;let path=''
    values.forEach((a,i)=>{const n=a[d];if(n==null){previous=false;return}path+=(previous?'L':'M')+x(i)+' '+y(n)+' ';previous=true})
    return <g key={d}><path d={path} fill="none" vectorEffect="non-scaling-stroke" stroke={colors[d]} strokeWidth="1.6"/>
      {values.map((a,i)=>a[d]!=null?<circle key={i} cx={x(i)} cy={y(a[d] as number)} r="1.6" fill={colors[d]}/>:null)}</g>})}
 {rows.map((r,i)=>!r.kept?<line key={i} x1={x(i)} x2={x(i)} y1="99" y2="105" stroke="#c59b60"/>:null)}
 <line x1={x(index)} x2={x(index)} y1="4" y2="105" stroke="#f0f3f7" strokeDasharray="3 3"/>
 </svg><footer><span>{dec(lowT,3)} s</span><span>范围 {dec(lo)} 至 {dec(hi)} {unit}</span><span>{dec(highT,3)} s</span></footer>
 </section>
}
