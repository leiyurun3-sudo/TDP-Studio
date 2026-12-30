import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowDownToLine, ArrowLeft, ArrowRight, Box, Camera, Check, ChevronRight, Crosshair, Database, Fingerprint, Layers3, ListFilter, Plus, ScanLine, Waves, X } from 'lucide-react'
import { api, post } from './model'
import { CloudCanvas, Trace } from './SensorPlots'
import { dec, defaults, kindNames, num, reasonNames, type Kind, type Recipe, type Report, type Row, type Run, type Source } from './sensorModel'
import './sensors.css'

function Field({label,value,onChange,step=1,min,max}:{label:string;value:number;onChange:(n:number)=>void;step?:number;min?:number;max?:number}) {
 return <label className="mm-field">{label}<input type="number" required value={Number.isFinite(value)?value:''} step={step} min={min} max={max}
 onChange={e=>onChange(e.currentTarget.valueAsNumber)} /></label>
}
function Pair({name,value}:{name:string;value:React.ReactNode}) {
 return <div className="mm-pair"><dt>{name}</dt><dd>{value}</dd></div>
}
function SourceRegister({done,close}:{done:(s:Source)=>void;close:()=>void}) {
 const [kind,setKind]=useState<Kind>('tum'),[error,setError]=useState(''),[posting,setPosting]=useState(false)
 const ref=useRef<HTMLDialogElement>(null)
 useEffect(()=>{ref.current?.showModal()},[])
 async function submit(e:FormEvent<HTMLFormElement>){
  e.preventDefault();const f=new FormData(e.currentTarget)
  setPosting(true);setError('')
  try{const s=await post<Source>('sensors/sources',{kind,title:f.get('title'),path:f.get('path'),
   calibration:f.get('calibration')||null,unit:f.get('unit')||'unknown',frame:f.get('frame')||null,basis:f.get('basis')||null});done(s)}
  catch(e){setError((e as Error).message)}finally{setPosting(false)}
 }
 return <dialog ref={ref} className="mm-dialog" onCancel={close}><form onSubmit={submit}>
  <header><h2>登记本地数据源</h2><button type="button" onClick={close} aria-label="关闭登记"><X size={15}/></button></header>
  <p>将采集目录或点云文件放入本地输入目录，填写其相对路径。</p><code>TDP_SENSOR_INPUTS</code>
  <label>采集名称<input name="title" required maxLength={120}/></label>
  <label>数据格式<select value={kind} onChange={e=>setKind(e.target.value as Kind)}>{Object.entries(kindNames).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
  <label>{kind==='cloud'?'点云文件':'采集目录'}<input name="path" required placeholder={kind==='cloud'?'imports/scan.ply':'imports/session-01'}/></label>
  {kind==='tum' && <label>已配准相机的 YAML 配置<input required name="calibration" placeholder="imports/camera.yaml"/><small>与内置 Freiburg 相机配置一致时可填 @tum-registered。</small></label>}
  {kind==='advio' && <small>读取同一设备的 frames.mov、frames.csv、accelerometer.csv、gyro.csv。</small>}
  {kind==='lerobot' && <small>读取 meta/info.json 中声明的 v3 视频和 Parquet 分片。</small>}
  {kind==='cloud' && <><label>原始单位<select name="unit"><option value="unknown">未知 · 保存原生坐标</option><option value="m">米</option><option value="cm">厘米</option><option value="mm">毫米</option></select></label>
  <label>坐标系<input name="frame"/></label><label>单位与坐标依据<input name="basis"/></label></>}
  {error && <p role="alert" className="mm-error">{error}</p>}
  <button className="primary" disabled={posting}>登记数据源</button>
 </form></dialog>
}
function Rules({source,recipe,change,busy,run}:{source:Source;recipe:Recipe;change:(r:Recipe)=>void;busy:boolean;run:()=>void}){
 const set=<K extends keyof Recipe>(key:K,value:Recipe[K])=>change({...recipe,[key]:value})
 function field(label:string,k:'episode'|'start'|'count'|'every'|'depth_ms'|'motion_ms'|'offset_us'|'near_m'|'far_m'|'stride',min:number,max:number,step=1){
  return <Field label={label} value={recipe[k]} min={min} max={max} step={step} onChange={v=>set(k,v)}/>
 }
 return <form className="mm-rules" onSubmit={e=>{e.preventDefault();run()}}><fieldset disabled={busy}><legend><ListFilter size={14}/> 处理参数</legend>
 {source.kind==='cloud'?<>
  <label className="mm-field">体素边长 · m<input type="number" min=".001" step="any" placeholder="保留全部" value={recipe.voxel_m??''}
    disabled={source.unit==='unknown'} onChange={e=>set('voxel_m',e.target.value===''?null:e.target.valueAsNumber)}/></label>
  {source.unit!=='unknown' && <><label className="mm-check"><input type="checkbox" checked={recipe.crop_min!==null}
    onChange={e=>change({...recipe,crop_min:e.target.checked?[-20,-20,-3]:null,crop_max:e.target.checked?[20,20,3]:null})}/>空间裁剪</label>
   {(['crop_min','crop_max'] as const).map((k,index)=>recipe[k] && <div className="mm-axis" key={k}><small>{index?'上界':'下界'} · m</small>
    {recipe[k]!.map((v,i)=><input key={i} type="number" required step="any" aria-label={(index?'上界':'下界')+'XYZ'[i]} value={v}
      onChange={e=>{const arr=[...recipe[k]!];arr[i]=e.target.valueAsNumber;set(k,arr)}}/>)}</div>)}</>}
 </>:<>
  {source.kind==='lerobot' && field('轨迹编号 · episode','episode',0,99999)}
  <div className="mm-fields">{field('起始序号','start',0,100000)}{field('读取条数','count',1,240)}</div>
  {field('每 N 条取一条','every',1,240)}
  {source.kind==='tum' && <>
   {field('RGB 与深度容差 · ms','depth_ms',0,1000,.1)}
   <Field label="最低有效深度 · %" value={Math.round(recipe.min_valid*100)} min={0} max={100} onChange={v=>set('min_valid',v/100)}/>
   <details><summary>深度与点云投影</summary><div className="mm-fields">{field('近裁面 · m','near_m',.001,1000,.001)}{field('远裁面 · m','far_m',.002,10000,.001)}</div>{field('像素采样步长','stride',1,64)}</details>
  </>}
  {(source.kind==='advio'||source.kind==='tum') && <>
   {field('惯性匹配容差 · ms','motion_ms',0,1000,.1)}
   <label className="mm-check"><input type="checkbox" checked={recipe.require_motion} onChange={e=>set('require_motion',e.target.checked)}/>保留惯性已匹配帧</label>
   <details><summary>设备时钟校正</summary>{field('惯性时钟偏移 · µs','offset_us',-60000000,60000000)}
    <label className="mm-field">校准依据<input required={recipe.offset_us!==0} value={recipe.offset_basis} onChange={e=>set('offset_basis',e.target.value)} /></label></details>
  </>}
  {source.kind==='lerobot' && <label className="mm-check"><input type="checkbox" checked={recipe.require_state_action} onChange={e=>set('require_state_action',e.target.checked)}/>要求状态和动作均可读</label>}
  <label className="mm-check"><input type="checkbox" checked={recipe.drop_warnings} onChange={e=>set('drop_warnings',e.target.checked)}/>排除带质量标志的记录</label>
  {!!recipe.exclude_frames.length && <button type="button" onClick={()=>set('exclude_frames',[])}>清除人工排除 · {recipe.exclude_frames.length} 帧</button>}
 </>}
 <button type="submit" className="primary mm-run" disabled={busy}><ScanLine size={16}/>{busy?'正在处理与校验…':'运行处理'}</button>
 </fieldset></form>
}

function FrameFacts({row}:{row:Row}){
 return <dl className="mm-facts">
  <Pair name="原始帧号" value={'#'+row.source_frame}/><Pair name="时钟域" value={row.clock}/>
  <Pair name={row.episode===null?'采集时刻 · ns':'episode 时间 · s'} value={row.episode===null?row.time_ns:dec(row.episode_s,6)}/>
  {Object.entries(row.video_s).map(([k,t])=><Pair key={k} name={'视频偏移 · '+k} value={dec(t,6)+' s'}/>)}
  {row.depth_time_ns && <><Pair name="深度时刻 · ns" value={row.depth_time_ns}/><Pair name="深度减 RGB" value={dec(row.depth_delta_ms,3)+' ms'}/>
   <Pair name="有效深度" value={dec((row.depth_valid??0)*100,1)+'%'}/><Pair name="相机坐标点" value={num(row.metric_points)}/></>}
  {Object.entries(row.motion).map(([k,m])=><div key={k} className="mm-evidence-group"><Pair name={k==='gyro'?'陀螺仪':'加速度计'} value={m?'第 '+m.line+' 行':'超出容差'}/>
   {m && <><Pair name="原始时刻 · s" value={m.timestamp_s}/><Pair name="有符号偏差" value={dec(m.delta_ms,3)+' ms'}/><Pair name={m.unit} value={m.values.map(x=>dec(x,3)).join(' · ')}/></>}</div>)}
  {[row.state,row.action].map((g,i)=>Object.entries(g).map(([key,v])=><Pair key={i+key} name={key} value={v.join(', ')}/>))}
  <Pair name="原始索引" value={row.observation_id}/>{row.files.map((f,i)=><Pair key={i} name={i?'':'源文件'} value={f}/>)}
 </dl>
}

export function FrameEvidence({runId,frame}:{runId:string;frame:number}){
 const [run,setRun]=useState<Run>(),[error,setError]=useState('')
 useEffect(()=>{let active=true;api<Run>('sensors/runs/'+runId).then(r=>active&&setRun(r)).catch(e=>active&&setError(e.message));return()=>{active=false}},[runId])
 const row=run?.rows.find(r=>r.review_frame===frame)
 return <div className="mm-frame-strip" data-testid="sensor-frame-evidence"><Waves size={15}/><b>源观测</b>
 {row && <><span>源帧 #{row.source_frame}</span><code>{row.time_text ?? row.episode_s} s</code>
  {Object.entries(row.motion).map(([k,m])=><span key={k}>{k==='gyro'?'角速度':'加速度'} {m?'第 '+m.line+' 行 · '+dec(m.delta_ms,3)+' ms':'缺失'}</span>)}
  {row.depth_delta_ms!=null && <span>深度 {dec(row.depth_delta_ms,2)} ms</span>}
  {Object.keys(row.action).length>0 && <span>动作 {Object.values(row.action)[0].join(', ')}</span>}</>}
 {error && <span>{error}</span>}<a href={'/?page=sensors&run='+runId+'&row='+(row?.ordinal||0)}>查看同步证据 <ChevronRight size={13}/></a></div>
}

export function SensorStudio(){
 const selectionTable=useRef<HTMLDivElement>(null)
 const params=useRef(new URLSearchParams(location.search)),[sources,setSources]=useState<Source[]>([])
 const [runs,setRuns]=useState<Report[]>([]),[sourceId,setSource]=useState(''),[recipe,setRecipe]=useState<Recipe>()
 const [runId,setRun]=useState(''),[detail,setDetail]=useState<Run>(),[index,setIndex]=useState(0),[visual,setVisual]=useState('rgb')
 const [busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[error,setError]=useState(''),[register,setRegister]=useState(false)
 const [checked,setChecked]=useState(''),[checkBusy,setCheckBusy]=useState(false)
 const source=sources.find(s=>s.id===sourceId)
 const [reload,setReload]=useState(0)
 useEffect(()=>{
  let active=true;setLoading(true);setError('')
  Promise.all([api<{sources:Source[]}>('sensors/sources'),api<Report[]>('sensors/runs')]).then(([s,h])=>{
   if(!active)return
   setSources(s.sources);setRuns(h)
   const requested=h.find(r=>r.id===params.current.get('run'))
   const first=s.sources.find(x=>x.id===(requested?.source.id||params.current.get('source')))||s.sources[0]
   if(first){const prior=requested||h.find(r=>r.source.id===first.id);setSource(first.id);setRecipe(prior?.recipe||defaults(first));setRun(prior?.id||'')}
   if(params.current.get('run') && !requested)setError('指定的处理记录在当前工作区中不存在')
  }).catch(e=>active&&setError(e.message)).finally(()=>active&&setLoading(false))
  return()=>{active=false}
 },[reload])
 useEffect(()=>{let active=true;setDetail(undefined);setChecked('')
  if(runId)api<Run>('sensors/runs/'+runId).then(r=>{
   if(!active)return;setDetail(r)
   const n=params.current.get('run')===r.report.id&&params.current.has('row')?Number(params.current.get('row')):-1
   setIndex(Number.isInteger(n)&&n>=0&&n<r.rows.length?n:Math.max(0,r.rows.findIndex(row=>row.kept)));setVisual(r.report.source.kind==='cloud'?'filtered':'rgb')
  }).catch(e=>active&&setError(e.message))
  return()=>{active=false}
 },[runId])
 function chooseSource(s:Source){
  const previous=runs.find(r=>r.source.id===s.id)
  setSource(s.id);setError('');setChecked('');setRecipe(previous?.recipe||defaults(s));setRun(previous?.id||'')
 }
 async function process(){
  if(!recipe||busy)return;setBusy(true);setError('');setChecked('')
  try{const r=await post<Report>('sensors/runs',recipe);setRuns(old=>[r,...old]);setRun(r.id);setIndex(0)}
  catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 async function review(){
  if(!detail||busy)return;setBusy(true);setError('')
  try{const link=await post<{url:string}>('sensors/runs/'+detail.report.id+'/review',{})
      location.assign(link.url+'&t='+(detail.rows[index]?.review_s??0))}
  catch(e){setError((e as Error).message);setBusy(false)}
 }
 async function verify(){
  setCheckBusy(true);setChecked('');try{const r=await api<{files:number}>('sensors/runs/'+runId+'/verify');setChecked(num(r.files)+' 个文件校验一致')}
  catch(e){setError((e as Error).message)}finally{setCheckBusy(false)}
 }
 const result=detail?.report.source.id===sourceId?detail:undefined, report=result?.report
 useEffect(()=>{
   if(!result || result.report.id!==runId)return
   const link=new URL(location.href)
   link.searchParams.set('page','sensors');link.searchParams.set('run',runId)
   if(result.rows.length)link.searchParams.set('row',String(index));else link.searchParams.delete('row')
   link.searchParams.delete('source')
   if(link.href!==location.href)history.replaceState(null,'',link)
 },[result,runId,index])
 const row=result?.rows[index],isCloud=source?.kind==='cloud'
 const mediaBase='/api/sensors/runs/'+runId+'/preview/'+(row?.ordinal??0)+'-'
 const activeVisual=isCloud?visual:row?.visuals.includes(visual)?visual:row?.visuals[0]
 useEffect(()=>{
   const table=selectionTable.current
   const current=table?.querySelector('tr.is-current')
   if(!table||!current)return
   const box=table.getBoundingClientRect()
   const active=current.getBoundingClientRect()
   const header=table.querySelector('thead')?.getBoundingClientRect().height ?? 0
   if(active.top<box.top+header)table.scrollTop+=active.top-box.top-header
   else if(active.bottom>box.bottom)table.scrollTop+=active.bottom-box.bottom
 },[result,index])
 function chooseRow(i:number){setIndex(i)}
 return <div className="sensor-studio" data-testid="sensor-studio">
 <aside className="mm-side"><header className="mm-dock"><Database size={14}/><h2>采集数据源</h2><button title="登记数据源" aria-label="登记数据源" disabled={busy} onClick={()=>setRegister(true)}><Plus size={15}/></button></header>
 <div className="mm-source-list">{sources.map(s=><button type="button" key={s.id} aria-pressed={s.id===sourceId} disabled={busy} onClick={()=>chooseSource(s)}>
   {s.kind==='cloud'?<Box size={16}/>:s.kind==='advio'?<Waves size={16}/>:s.kind==='lerobot'?<Layers3 size={16}/>:<Camera size={16}/>}
   <span>{s.title}<small>{kindNames[s.kind]}</small></span></button>)}</div>
 {source && recipe && <Rules key={source.id} source={source} recipe={recipe} change={setRecipe} busy={busy} run={process}/>}</aside>
 <div className="mm-center"><header className="mm-title"><div><small>{source?.origin||'本地采集'}</small><h1>{source?.title||'多模态数据台'}</h1></div>
 {source && <span>{source.streams.join(' / ')}</span>}</header>
 {error && <div className="mm-error" role="alert">{error} <button onClick={()=>source?setError(''):setReload(x=>x+1)}>{source?'关闭':'重试'}</button></div>}
 {report && result ? <>
 <div className="mm-selection-summary" role="status">本批保留 <strong>{num(report.kept)} / {num(report.scanned)}</strong> {isCloud?'点':'帧'}
   {!!report.dropped && <small>已排除 {num(report.dropped)} {isCloud?'点':'帧'}</small>}</div>
 <div className="mm-monitor"><header><div className="mm-monitor-tabs">
 {(isCloud?['cloud','filtered']:['rgb','depth','cloud'].filter(v=>source?.kind==='tum'||v==='rgb')).map(v=><button type="button" key={v} aria-pressed={activeVisual===v} disabled={!isCloud&&!row?.visuals.includes(v)} onClick={()=>setVisual(v)}>{{rgb:'RGB 画面',depth:'深度图',cloud:isCloud?'原始点云':'彩色点云',filtered:'筛选结果'}[v]}</button>)}</div>
 <small>{isCloud?(source?.frame||'源坐标系'):'原始帧 #'+(row?.source_frame??'—')}</small></header>
 <div className="mm-stage">{activeVisual==='cloud'||activeVisual==='filtered'?<CloudCanvas url={mediaBase+activeVisual+'.json'}/>:activeVisual?<img alt={activeVisual==='depth'?'实际深度着色预览':'采集相机画面'} src={mediaBase+activeVisual+'.jpg'}/>:<span>该条观测无可用画面</span>}</div>
 {row && <footer className="mm-scrub"><button aria-label="上一条观测" disabled={index===0} onClick={()=>chooseRow(index-1)}><ArrowLeft size={15}/></button>
 <input type="range" aria-label="浏览原始记录" min={0} max={result.rows.length-1} step={1} value={index} onChange={e=>chooseRow(Number(e.target.value))}/>
 <button aria-label="下一条观测" disabled={index>=result.rows.length-1} onClick={()=>chooseRow(index+1)}><ArrowRight size={15}/></button>
 <small>{index+1} / {result.rows.length}</small></footer>}</div>
 {!!result.rows.length && <Trace rows={result.rows} index={index} choose={chooseRow}/>}
 <section className="mm-ledger"><header><h3>{isCloud?'空间筛选记录':'逐帧选择记录'}</h3><small>{isCloud?'原始行号随 NPZ 保存':'点击一行定位原始观测'}</small></header>
 {isCloud?<dl>{Object.entries(report.reasons).map(([k,v])=><Pair key={k} name={reasonNames[k]||k} value={num(v)}/>)}</dl>:
 <div className="mm-table-scroll" ref={selectionTable}><table><thead><tr><th>源帧</th><th>原始时间 · s</th><th>状态</th><th>选择依据</th></tr></thead><tbody>
 {result.rows.map((r,i)=><tr key={r.ordinal} className={i===index?'is-current':''} onClick={()=>chooseRow(i)}>
 <td><button aria-label={'定位源帧 '+r.source_frame} onClick={()=>chooseRow(i)}>#{r.source_frame}</button></td><td>{r.time_text??dec(r.episode_s,6)}</td>
 <td className={r.kept?'mm-good':'mm-warn'}>{r.kept?'保留':'排除'}</td><td>{r.reasons.length?r.reasons.map(k=>reasonNames[k]||k).join('、'):'符合参数'}</td></tr>)}
 </tbody></table></div>}</section>
 </>:<div className="mm-empty"><ScanLine size={36}/><h2>{busy?'正在读取原始数据':loading?'正在载入数据源':runId?'正在载入处理记录':source?'选择区间后运行处理':'登记采集数据'}</h2>
 <p>{busy?'正在生成可复核的数据包。':source?.path??'可登记自己的采集，或用启动脚本的 -Demo 参数生成检验台示例。'}</p></div>}</div>
 <aside className="mm-right"><header className="mm-dock"><Fingerprint size={15}/><h2>观测与交付</h2></header>
 <label className="mm-field">处理历史<select aria-label="处理历史" value={runId} disabled={busy} onChange={e=>{const r=runs.find(x=>x.id===e.target.value);if(r)setRecipe(r.recipe);setRun(e.target.value)}}>
 {!runId&&<option value="">当前数据源尚无记录</option>}{runs.filter(r=>r.source.id===sourceId).map(r=><option key={r.id} value={r.id}>{new Date(r.created).toLocaleString('zh-CN',{hour12:false})} · {r.kept}/{r.scanned}</option>)}</select></label>
 {report && <><div className="mm-actions">
 {!isCloud && <button title={row?.kept?"将此保留帧送入视频标注":"请先选择一条保留帧"} className="primary" disabled={busy||!row?.kept||!report.review_frames} onClick={review}><Crosshair size={14}/> 打开视频标注</button>}
 <a href={'/api/sensors/runs/'+runId+'/download'} download><ArrowDownToLine size={14}/> 下载数据包</a>
 <button onClick={verify} disabled={checkBusy||busy}><Check size={14}/> 校验交付</button></div>
 {checked && <small role="status" className="mm-good">{checked}</small>}
 <p className="mm-recipe-note">{recipe && JSON.stringify(recipe)!==JSON.stringify(report.recipe)?'参数已修改，运行后生成新批次。':''}</p>
 {!!Object.keys(report.alignment||{}).length && <details className="mm-alignment"><summary>区间内时间匹配</summary><dl>{Object.entries(report.alignment).map(([k,a])=><Pair key={k} name={k==='depth'?'深度':k==='gyro'?'陀螺仪':'加速度'} value={a.matched+'/'+a.total+' · P95 '+dec(a.p95_abs_ms,3)+' ms'}/>)}</dl><small>匹配数 / 读取数。P95 取成功匹配帧的绝对时间差。</small></details>}
 {row && <><header className="mm-section">观测证据 <span className={row.kept?'mm-good':'mm-warn'}>{row.kept?'已保留':'已排除'}</span></header><FrameFacts row={row}/>
 {recipe && <label className="mm-check"><input type="checkbox" disabled={busy} checked={recipe.exclude_frames.includes(row.source_frame)}
 onChange={e=>setRecipe({...recipe,exclude_frames:e.target.checked?[...recipe.exclude_frames,row.source_frame]:recipe.exclude_frames.filter(f=>f!==row.source_frame)})}/>下次运行排除此原始帧</label>}</>}
 {report.camera && <dl><Pair name="标定 ID" value={report.camera.calibration_id}/><Pair name="坐标系" value={report.camera.frame}/><Pair name="深度计数 / m" value={report.camera.depth_scale}/></dl>}
 {isCloud && <dl><Pair name="源文件" value={source?.path}/><Pair name="坐标系" value={source?.frame||'未声明'}/><Pair name="单位依据" value={source?.basis||'未声明'}/><Pair name="采集时刻" value="文件未提供"/></dl>}
 </>}
 </aside>
 {register&&<SourceRegister close={()=>setRegister(false)} done={s=>{setSources(old=>[...old.filter(x=>x.id!==s.id),s]);chooseSource(s);setRegister(false)}}/>}
 </div>
}
