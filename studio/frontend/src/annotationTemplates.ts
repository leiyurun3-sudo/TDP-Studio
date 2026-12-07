import type { SchemaField } from './model'

type AnnotationTemplate = {
  name: string
  guidelines: string
  input_contract: string
  answer_contract: string
  schema: {
    type: 'object'
    properties: Record<string, SchemaField>
    required: string[]
    additionalProperties: false
  }
}

function timedField(title: string, widget: 'keyframe_timestamp' | 'temporal_segment'): SchemaField {
  const frameKeys = widget === 'keyframe_timestamp' ? ['frame'] : ['start_frame', 'end_frame']
  return {
    title,
    type: 'object',
    'x-widget': widget,
    properties: {
      slot: { type: 'string' },
      ...Object.fromEntries(frameKeys.map((key) => [key, { type: 'integer', minimum: 0 }])),
    },
    required: ['slot', ...frameKeys],
    additionalProperties: false,
  }
}

const tennisAnnotationTemplate: AnnotationTemplate = {
  name: '网球回合 · 轨迹与击球事件',
  guidelines: '在画面上选定回合可见的首帧和末帧。为同一个球员、球或球拍持续使用同一对象 ID。以球心记录位置，以框标球员，以折线记录球拍轮廓或场线。每次能看清的触球单独添加一条击球事件。只能确定部分动作时，在复核备注中写明画面依据。',
  input_contract: '一个或多个网球视频通道。对齐后的多机位可共用对象 ID，每处观测保留自己的通道和原片帧号。',
  answer_contract: '二维点采用原图归一化坐标，原点位于左上角。区间两端均包含在内。触球、落地和飞行区间各自绑定所选通道的原片帧号。',
  schema: {
    type: 'object',
    properties: {
      rally_window: timedField('回合可见区间', 'temporal_segment'),
      court_objects: {
        title: '球、球员与球拍',
        type: 'array',
        'x-widget': 'spatial_observations',
        maxItems: 512,
      },
      strokes: {
        title: '逐次击球',
        type: 'array',
        'x-widget': 'event_group',
        maxItems: 200,
        items: {
          type: 'object',
          properties: {
            contact: timedField('触球帧', 'keyframe_timestamp'),
            actor: { type: 'string', title: '击球球员的对象 ID', maxLength: 80 },
            stroke: {
              type: 'string', title: '击球类型',
              enum: ['发球', '正手', '反手', '截击', '高压', '放小球', '其他', '待判定'],
            },
            flight: timedField('球的可见飞行区间', 'temporal_segment'),
            landing: timedField('首次落地帧', 'keyframe_timestamp'),
          },
          required: ['contact'],
          additionalProperties: false,
        },
      },
      quality_flags: {
        type: 'array', title: '画面质量标记', 'x-widget': 'multi_choice', uniqueItems: true,
        items: { type: 'string', enum: ['运动模糊', '目标遮挡', '球出画', '镜头切换', '机位时间待复核'] },
      },
      review_note: { title: '复核备注', type: 'string', maxLength: 2000 },
    },
    required: ['rally_window'],
    additionalProperties: false,
  },
}

function geometry(title: string): SchemaField {
  return { type: 'array', title, 'x-widget': 'spatial_observations', maxItems: 512 }
}

function events(title: string, properties: Record<string, SchemaField>, required: string[]): SchemaField {
  return {
    type: 'array', title, 'x-widget': 'event_group', maxItems: 200,
    items: { type: 'object', properties, required, additionalProperties: false },
  }
}

const pickPlaceTemplate: AnnotationTemplate = {
  name: '机器人取放 · 接触与释放',
  input_contract: '一个或多个能看到机械臂、目标物体或容器的相机通道。任务指令来自采集记录。',
  guidelines: '抄录任务指令，将可见操作按接近、抓取、搬运、放置和撤回分段。记录首次可见接触和释放帧，并在图像中为机械手和目标物体分配持续对象 ID。结局按相机可见证据判定。',
  answer_contract: '每段和每个事件保留机位与原片帧号。画面遮挡时可留空接触和释放帧，在复核备注中说明依据。',
  schema: {
    type: 'object',
    properties: {
      instruction: { title: '任务指令', type: 'string', minLength: 1, maxLength: 2000 },
      phases: events('逐段操作', {
        skill: { type: 'string', title: '阶段', enum: ['接近', '抓取', '搬运', '放置', '撤回', '其他'] },
        interval: timedField('阶段区间', 'temporal_segment'),
      }, ['skill', 'interval']),
      contact: timedField('首次可见接触', 'keyframe_timestamp'),
      release: timedField('首次可见释放', 'keyframe_timestamp'),
      targets: geometry('末端执行器、物体与容器'),
      outcome: { title: '取放结果', type: 'string', enum: ['目标已放入预定位置', '目标偏离预定位置', '动作中断', '画面证据不足'] },
      review_note: { title: '复核备注', type: 'string', maxLength: 2000 },
    },
    required: ['instruction', 'outcome'],
    additionalProperties: false,
  },
}

const deviceActionTemplate: AnnotationTemplate = {
  name: '设备动作 · 触发复核',
  input_contract: '使用能看到设备和外部触发信号的视频。若指示灯、按钮或动作响应在另一台相机中，选对应通道记录。',
  guidelines: '圈出设备动作区间，为每次可见指令或响应添加记录。判断误触和漏触时，注明画面中的触发条件、响应与观察时窗。触发条件或响应不可见时选待核验。',
  answer_contract: '帧号对应所选机位的原片。传感器证据与画面观察分列，只有录像时选择“仅视频，传感器未核验”。',
  schema: {
    type: 'object',
    properties: {
      window: timedField('视频复核区间', 'temporal_segment'),
      triggers: events('逐次触发与响应', {
        cue: timedField('观察帧', 'keyframe_timestamp'),
        observed: { title: '可见事件', type: 'string', enum: ['按键或指令出现', '指示灯变化', '执行机构启动', '执行机构停止', '其他可见事件'] },
        interval: timedField('响应观察窗', 'temporal_segment'),
        assessment: { title: '与可见触发条件对照', type: 'string', enum: ['响应匹配', '确认误触', '确认漏触', '待核验'] },
        evidence: { title: '对照依据', type: 'string', maxLength: 1000 },
      }, ['cue', 'observed']),
      regions: geometry('被观察的按钮、指示灯或执行器'),
      evidence_source: { title: '证据来源', type: 'string', enum: ['仅视频，传感器未核验', '已人工对照外部采集记录'] },
      quality_note: { title: '质量说明与外部记录编号', type: 'string', maxLength: 2000 },
    },
    required: ['window', 'evidence_source'],
    additionalProperties: false,
  },
}

export const annotationTemplates = {
  tennis: { label: '网球回合', preset: tennisAnnotationTemplate },
  pick_place: { label: '机器人取放', preset: pickPlaceTemplate },
  device: { label: '设备动作复核', preset: deviceActionTemplate },
}
export type TemplateKey = keyof typeof annotationTemplates
