import { describe, expect, it } from 'vitest'
import { isRecorderSupported, recorderExt } from '../src/components/chat/chat-recorder'

describe('语音：录音容器扩展名嗅探（recorderExt）', () => {
  it('webm/ogg/mp4/wav 各归各位', () => {
    expect(recorderExt('audio/webm;codecs=opus')).toBe('webm')
    expect(recorderExt('audio/webm')).toBe('webm')
    expect(recorderExt('audio/ogg;codecs=opus')).toBe('ogg')
    expect(recorderExt('audio/mp4')).toBe('mp4')
    expect(recorderExt('audio/aac')).toBe('mp4')
    expect(recorderExt('audio/wav')).toBe('wav')
  })

  it('未知容器回落 webm（Chrome 默认轨道）', () => {
    expect(recorderExt('')).toBe('webm')
    expect(recorderExt('audio/x-unknown')).toBe('webm')
  })
})

describe('语音：支持性判定（isRecorderSupported）', () => {
  it('happy-dom 无 mediaDevices/MediaRecorder → false（按钮由调用方降级）', () => {
    expect(isRecorderSupported()).toBe(false)
  })
})
