/**
 * 麦克风录音（2026-10-17 语音转写入口）：MediaRecorder 薄封装。
 * startRecording → 授权 + 开始采集；handle.stop() → 停止并聚合 Blob
 * （audio/webm;opus 优先）。授权拒绝/不支持抛错由调用方 toast。
 */

export interface RecorderHandle {
  /** 停止录音并返回音频 Blob（resolve 于 onstop，含最后一帧） */
  stop(): Promise<Blob>
}

export function isRecorderSupported(): boolean {
  return (
    typeof navigator !== 'undefined'
    && !!navigator.mediaDevices?.getUserMedia
    && typeof MediaRecorder !== 'undefined'
  )
}

/** 录音 Blob 的容器扩展名（转写端点 ?ext= 嗅探用） */
export function recorderExt(mimeType: string): string {
  if (mimeType.includes('webm')) return 'webm'
  if (mimeType.includes('ogg')) return 'ogg'
  if (mimeType.includes('mp4') || mimeType.includes('aac')) return 'mp4'
  if (mimeType.includes('wav')) return 'wav'
  return 'webm'
}

export async function startRecording(): Promise<RecorderHandle> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
  const mimeType = candidates.find((m) => MediaRecorder.isTypeSupported(m)) ?? ''
  const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
  const chunks: Blob[] = []
  rec.ondataavailable = (e: BlobEvent) => {
    if (e.data.size > 0) chunks.push(e.data)
  }
  const stopped = new Promise<Blob>((resolve) => {
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop())
      resolve(new Blob(chunks, { type: rec.mimeType || 'audio/webm' }))
    }
  })
  rec.start()
  return {
    stop(): Promise<Blob> {
      if (rec.state !== 'inactive') rec.stop()
      return stopped
    },
  }
}
