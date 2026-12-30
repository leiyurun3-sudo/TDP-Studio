export type Kind = 'tum' | 'advio' | 'lerobot' | 'cloud'
export type Source = {id:string;title:string;kind:Kind;path:string;origin:string;streams:string[];unit:string;frame?:string;basis?:string}
export type Recipe = {
 source:string; exclude_frames:number[]; start:number; count:number; every:number; episode:number; depth_ms:number; motion_ms:number;
 offset_us:number; offset_basis:string; min_valid:number; near_m:number; far_m:number; stride:number;
 require_motion:boolean; require_state_action:boolean; drop_warnings:boolean; voxel_m:number|null;
 crop_min:number[]|null; crop_max:number[]|null
}
export type Report = {
 id:string;created:string;source:Source;recipe:Recipe;available:number;scanned:number;kept:number;dropped:number;
 review_frames:number;metric_points:number|null;reasons:Record<string,number>;verification:{verified:boolean};primary:string;
 alignment:Record<string,{matched:number;total:number;mean_abs_ms:number|null;p95_abs_ms:number|null;max_abs_ms:number|null}>;reference_clock:string|null;camera:{calibration_id:string;frame:string;depth_scale:number}|null
}
export type SensorReading = {file:string;line:number;timestamp_s:string;timestamp_ns:string;delta_ms:number;unit:string;values:number[];reused:boolean}
export type Row = {
 ordinal:number;source_frame:number;episode:number|null;observation_id:string;time_ns:string;time_text:string|null;clock:string;
 episode_s:number|null;video_s:Record<string,number>;depth_delta_ms:number|null;depth_time_ns:string|null;
 depth_valid:number|null;metric_points:number|null;kept:boolean;review_frame:number|null;review_s:number|null;
 cameras:string[];status:string;flags:string[];reasons:string[];visuals:string[];files:string[];
 motion:Record<string,SensorReading|null>;state:Record<string,(number|null)[]>;action:Record<string,(number|null)[]>
}
export type Run = {report:Report;rows:Row[]}
export type Cloud = {total:number;frame:string|null;unit:string;xyz:number[][];colors:number[][]|null}
export const reasonNames:Record<string,string> = {manual_exclusion:'人工排除',missing_image:'相机画面缺失',non_increasing_time:'采样时刻重复或逆序',
 missing_depth:'容差内缺少可用深度',low_valid_depth:'有效深度占比不足',no_valid_geometry:'缺少有效三维点',
 unmatched_motion:'惯性采样未对齐',missing_state_action:'状态或动作缺失',nonfinite_vector:'数值含无穷或空值',
 quality_gate:'质量标志未通过',subsample:'按步长跳过',removed_crop:'空间裁剪',removed_nonfinite:'非有限坐标',removed_voxel:'体素合并'}
export const kindNames:Record<Kind,string> = {tum:'RGB-D 序列',advio:'视觉惯性记录',lerobot:'示教轨迹',cloud:'三维扫描'}
export function defaults(s:Source):Recipe {
 return {source:s.id,exclude_frames:[],start:0,count:s.kind==='advio'?60:24,every:1,episode:0,depth_ms:15,motion_ms:s.kind==='advio'?4:6,
 offset_us:0,offset_basis:'',min_valid:.65,near_m:.2,far_m:10,stride:4,require_motion:s.streams.includes('加速度'),
 require_state_action:true,drop_warnings:false,voxel_m:s.kind==='cloud' && s.unit!=='unknown'?.20:null,crop_min:null,crop_max:null}
}
export const num = (n:number|null|undefined) => n == null ? '—' : n.toLocaleString('en-US')
export const dec = (n:number|null|undefined, digits=2) => n == null ? '—' : n.toFixed(digits)
