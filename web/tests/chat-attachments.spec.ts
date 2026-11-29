import { describe, expect, it, vi } from 'vitest'
import {
  ATTACH_MAX_FILES,
  ATTACH_MAX_IMAGES,
  ATTACH_MAX_TOTAL_CHARS,
  ATTACH_UPLOAD_MAX_BYTES,
  buildAttachmentPayload,
  buildFolderReference,
  buildSkippedManifest,
  isFileRefPayload,
  isFolderRefName,
  isImageName,
  isImagePayload,
  isSupportedName,
  isUploadedRefPayload,
  folderRootOf,
  formatSize,
  pickFiles,
  type PickedFile,
} from '../src/components/chat/chat-attachments'

/** 结构等价替身（pickFiles 只读 name/size；buildAttachmentPayload 额外读 text()） */
function makeSource(name: string, size: number, content = ''): PickedFile['source'] {
  return { name, size, text: async () => content }
}

function makePicked(name: string, content: string, path?: string, size?: number): PickedFile {
  return {
    source: makeSource(name, size ?? content.length, content),
    path: path ?? name,
  }
}

describe('附件：扩展名轨道判定（isSupportedName）', () => {
  it('白名单内（大小写不敏感）→ 内容轨', () => {
    expect(isSupportedName('a.txt')).toBe(true)
    expect(isSupportedName('B.MD')).toBe(true)
    expect(isSupportedName('c.tsx')).toBe(true)
    expect(isSupportedName('d.Query_结果.CSV')).toBe(true)
  })

  it('白名单外与无扩展名 → 引用轨（全格式不再拒收）', () => {
    expect(isSupportedName('app.exe')).toBe(false)
    expect(isSupportedName('报表.xlsx')).toBe(false)
    expect(isSupportedName('合同.docx')).toBe(false)
    expect(isSupportedName('scan.pdf')).toBe(false)
    expect(isSupportedName('Makefile')).toBe(false)
    expect(isSupportedName('.gitignore')).toBe(false)
  })
})

describe('附件：FileList 筛选（pickFiles，全格式口径）', () => {
  it('文件模式：全格式入列（二进制/无扩展名进引用轨），仅文本轨字节超限跳过', () => {
    const outcome = pickFiles(
      [
        makeSource('keep.txt', 10),
        makeSource('img.png', 999),
        makeSource('noext', 5),
        makeSource('big.md', 600_000),
        makeSource('keep2.json', 10),
      ],
      ['keep.txt', 'img.png', 'noext', 'big.md', 'keep2.json'],
    )
    expect(outcome.accepted.map((p) => p.path)).toEqual(['keep.txt', 'img.png', 'noext', 'keep2.json'])
    expect(outcome.skippedNoise).toEqual([])
    expect(outcome.skippedOversize).toEqual([{ path: 'big.md', size: 600_000 }])
    expect(outcome.skippedCap).toEqual([])
  })

  it('文件夹模式：相对路径段过滤（点开头/node_modules/dist 等），噪音段不登记', () => {
    const outcome = pickFiles(
      [
        makeSource('a.ts', 10),
        makeSource('b.ts', 10),
        makeSource('c.txt', 10),
        makeSource('d.txt', 10),
        makeSource('e.txt', 10),
        makeSource('f.log', 10),
        makeSource('g.txt', 10),
      ],
      [
        'proj/src/a.ts',
        'proj/.git/config.bak.txt',
        'proj/node_modules/pkg/index.js',
        'proj/__pycache__/x.py.txt',
        'proj/dist/bundle.js',
        '.hidden/readme.txt',
        'proj/docs/f.log',
      ],
    )
    expect(outcome.accepted.map((p) => p.path)).toEqual(['proj/src/a.ts', 'proj/docs/f.log'])
    expect(outcome.skippedNoise.map((e) => e.path)).toEqual([
      'proj/.git/config.bak.txt',
      'proj/node_modules/pkg/index.js',
      'proj/__pycache__/x.py.txt',
      'proj/dist/bundle.js',
      '.hidden/readme.txt',
    ])
    expect(outcome.skippedOversize).toEqual([])
  })

  it('文件数上限：采满 50 后余量计入 skippedCap（带名带大小）', () => {
    const sources = Array.from({ length: ATTACH_MAX_FILES + 3 }, (_, i) => makeSource(`f${i}.txt`, 1))
    const outcome = pickFiles(sources, sources.map((s) => s.name))
    expect(outcome.accepted).toHaveLength(ATTACH_MAX_FILES)
    expect(outcome.skippedCap).toEqual([
      { path: 'f50.txt', size: 1 },
      { path: 'f51.txt', size: 1 },
      { path: 'f52.txt', size: 1 },
    ])
  })
})

describe('附件：payload 组装（buildAttachmentPayload，全格式）', () => {
  it('单文件超 100_000 字符截断并留标记（总长仍 ≤ 上限）', async () => {
    const big = 'x'.repeat(120_000)
    const { items } = await buildAttachmentPayload([makePicked('big.txt', big)])
    expect(items).toHaveLength(1)
    const content = items[0].content
    expect(content.length).toBeLessThanOrEqual(100_000)
    expect(content).toContain('（附件过长，已截断至前')
    expect(content).toContain('原文件共 120000 字符')
  })

  it('合计超 200_000 整文件剔除且 dropped 留名留大小（恰 200_000 边界保留）', async () => {
    const half = 'a'.repeat(120_000)
    const small = 'b'.repeat(10)
    const { items, dropped } = await buildAttachmentPayload([
      makePicked('first.txt', half),
      makePicked('second.txt', half),
      makePicked('third.txt', small),
    ])
    // 各文件先截断至 ≤100_000：first+second 恰 200_000 边界保留，third 从尾部剔除
    expect(items.map((i) => i.filename)).toEqual(['first.txt', 'second.txt'])
    expect(dropped).toEqual([{ path: 'third.txt', size: 10 }])
    expect(items[0].content.length).toBeLessThanOrEqual(ATTACH_MAX_TOTAL_CHARS)
  })

  it('非白名单扩展 → 文件引用条目（不读内容），引用条目几乎无预算压力', async () => {
    const { items } = await buildAttachmentPayload([
      makePicked('报表.xlsx', 'PK__garbage__', undefined, 250_000),
      makePicked('scan.pdf', '%PDF-1.7', undefined, 1_800_000),
    ])
    expect(items).toHaveLength(2)
    for (const item of items) {
      expect(isFileRefPayload(item)).toBe(true)
      expect(item.content).toContain('未上传内容')
      expect(item.content).toContain('read_local_file')
      expect(item.content).not.toContain('garbage')
      expect(item.content).not.toContain('PDF-1.7')
    }
    expect(items[0].content).toContain('244.1 KB')
    expect(items[1].content).toContain('1.7 MB')
  })

  it('白名单扩展但内容含 NUL 字节 → 降级文件引用（防改名二进制乱码入上下文）', async () => {
    const { items } = await buildAttachmentPayload([
      makePicked('fake.txt', `abc\u0000def${'x'.repeat(9000)}`, undefined, 42),
    ])
    expect(items).toHaveLength(1)
    expect(isFileRefPayload(items[0])).toBe(true)
    expect(items[0].content).not.toContain('abc')
  })

  it('预算内文本全量保留且顺序不变；文本与引用混排', async () => {
    const { items, dropped } = await buildAttachmentPayload([
      makePicked('a.md', '# 标题'),
      makePicked('b.py', 'print(1)'),
      makePicked('c.docx', 'binary-ish'),
    ])
    expect(dropped).toEqual([])
    expect(items[0]).toEqual({ filename: 'a.md', content: '# 标题' })
    expect(items[1]).toEqual({ filename: 'b.py', content: 'print(1)' })
    expect(isFileRefPayload(items[2])).toBe(true)
  })
})

describe('附件：目录引用（buildFolderReference，清单带类型/大小）', () => {
  const entries = [
    { path: 'proj/src/a.ts', size: 1024 },
    { path: 'proj/.git/config.txt', size: 10 },
    { path: 'proj/node_modules/pkg/index.js', size: 10 },
    { path: 'proj/报表.xlsx', size: 2 * 1024 * 1024 },
    { path: 'proj/README.md', size: 999 },
    { path: 'proj/dist/app.js', size: 10 },
  ]

  it('只挂文件夹名/路径与相对路径清单（带大小+文本/二进制），不读任何文件内容', () => {
    const ref = buildFolderReference(entries)
    expect(ref).not.toBeNull()
    expect(ref!.item.filename).toBe('proj/')
    expect(isFolderRefName(ref!.item.filename)).toBe(true)
    expect(ref!.item.content).toContain('【目录引用】proj/')
    expect(ref!.item.content).toContain('共 3 个文件')
    expect(ref!.item.content).toContain('- proj/src/a.ts（1 KB，文本）')
    expect(ref!.item.content).toContain('- proj/README.md（999 B，文本）')
    expect(ref!.item.content).toContain('- proj/报表.xlsx（2 MB，二进制）')
    expect(ref!.item.content).not.toContain('node_modules')
    expect(ref!.item.content).not.toContain('dist/')
    expect(ref!.fileCount).toBe(3)
  })

  it('清单条目超上限截断并留标记，总量仍 ≤ 100_000（schema 闸）', () => {
    const many = Array.from({ length: 300 }, (_, i) => ({
      path: `big/f${String(i).padStart(4, '0')}.txt`,
      size: i + 1,
    }))
    const ref = buildFolderReference(many)
    expect(ref).not.toBeNull()
    expect(ref!.fileCount).toBe(300)
    expect(ref!.item.content).toContain('清单仅列前 200 个')
    expect(ref!.item.content).not.toContain('f0250')
    expect(ref!.item.content.length).toBeLessThanOrEqual(100_000)
  })

  it('无相对路径（个别环境 webkitdirectory 不可用）返回 null 供调用方回落', () => {
    expect(buildFolderReference([{ path: 'plain.txt', size: 1 }, { path: 'a.md', size: 1 }])).toBeNull()
    expect(buildFolderReference([])).toBeNull()
  })
})

describe('附件：本机绝对路径登记（2026-10-20 2.1.57，Electron File.path）', () => {
  it('pickFiles 透传 source.path → accepted 与 skipped 条目带 absPath（浏览器无 path 时缺省）', () => {
    const outcome = pickFiles(
      [
        { name: 'a.docx', size: 10, text: async () => '', path: 'D:\\资料\\a.docx' },
        { name: 'b.md', size: 600_000, text: async () => '' },
      ],
      ['a.docx', 'b.md'],
    )
    expect(outcome.accepted[0].absPath).toBe('D:\\资料\\a.docx')
    expect(outcome.skippedOversize).toEqual([
      { path: 'b.md', size: 600_000, absPath: undefined },
    ])
  })

  it('2.1.60 m10Native.getPathForFile 优先于 legacy File.path（Electron 32+ 移除 File.path）', () => {
    ;(globalThis as Record<string, unknown>).m10Native = {
      getPathForFile: (f: unknown) => `E:\\native\\${(f as { name: string }).name}`,
    }
    try {
      const outcome = pickFiles(
        [
          { name: 'a.docx', size: 10, text: async () => '', path: 'D:\\legacy\\a.docx' },
        ],
        ['a.docx'],
      )
      expect(outcome.accepted[0].absPath).toBe('E:\\native\\a.docx')
    } finally {
      delete (globalThis as Record<string, unknown>).m10Native
    }
  })

  it('2.1.60 m10Native 异常/空串回落 legacy File.path，均缺省 → undefined', () => {
    ;(globalThis as Record<string, unknown>).m10Native = {
      getPathForFile: () => {
        throw new Error('boom')
      },
    }
    try {
      const outcome = pickFiles(
        [{ name: 'a.docx', size: 10, text: async () => '', path: 'D:\\legacy\\a.docx' }],
        ['a.docx'],
      )
      expect(outcome.accepted[0].absPath).toBe('D:\\legacy\\a.docx')
    } finally {
      delete (globalThis as Record<string, unknown>).m10Native
    }
    ;(globalThis as Record<string, unknown>).m10Native = { getPathForFile: () => '' }
    try {
      const outcome = pickFiles(
        [{ name: 'b.md', size: 10, text: async () => '' }],
        ['b.md'],
      )
      expect(outcome.accepted[0].absPath).toBeUndefined()
    } finally {
      delete (globalThis as Record<string, unknown>).m10Native
    }
  })

  it('文件引用条目带【本机绝对路径】，指引直接 read_local_file 不再询问用户', async () => {
    const { items } = await buildAttachmentPayload([
      { source: { name: '报表.xlsx', size: 250_000, text: async () => 'PK' }, path: '报表.xlsx', absPath: 'D:\\资料\\报表.xlsx' },
    ])
    expect(isFileRefPayload(items[0])).toBe(true)
    expect(items[0].content).toContain('【本机绝对路径】D:\\资料\\报表.xlsx')
    expect(items[0].content).toContain('无需再向用户询问路径')
    expect(items[0].content).not.toContain('请向用户询问其绝对路径')
  })

  it('目录引用带【目录绝对路径】与拼接示例（上级+相对路径，不重复目录段）', () => {
    const ref = buildFolderReference([
      { path: '0-M10 CLOUD/1.pptx', size: 1000, absPath: 'D:\\资料\\0-M10 CLOUD\\1.pptx' },
      { path: '0-M10 CLOUD/2.docx', size: 10, absPath: 'D:\\资料\\0-M10 CLOUD\\2.docx' },
    ])
    expect(ref).not.toBeNull()
    expect(ref!.item.content).toContain('【目录绝对路径】D:\\资料\\0-M10 CLOUD')
    expect(ref!.item.content).toContain('D:\\资料\\0-M10 CLOUD\\1.pptx')
    expect(ref!.item.content).not.toContain('0-M10 CLOUD\\0-M10 CLOUD')
    expect(ref!.item.content).toContain('无需向用户询问路径')
  })

  it('folderRootOf：盘符/正斜杠/UNC/根级/缺 absPath', () => {
    expect(folderRootOf([{ path: 'p/f', size: 1, absPath: 'D:/资料/0-M10/1.pptx' }], '0-M10')).toBe('D:\\资料')
    expect(folderRootOf([{ path: 'p/f', size: 1, absPath: '\\\\srv\\share\\proj\\f.txt' }], 'proj')).toBe('\\\\srv\\share')
    expect(folderRootOf([{ path: '0-M10/f', size: 1, absPath: '0-M10\\f.txt' }], '0-M10')).toBeNull()
    expect(folderRootOf([{ path: '0-M10/f', size: 1 }], '0-M10')).toBeNull()
    expect(folderRootOf([{ path: '0-M10/f', size: 1, absPath: 'D:\\别处\\f.txt' }], '0-M10')).toBeNull()
  })

  it('登记清单条目带【本机绝对路径】（有 absPath 才带）', () => {
    const item = buildSkippedManifest([
      { path: 'big.log', size: 10, absPath: 'D:\\日志\\big.log' },
      { path: 'docs/f52.txt', size: 1 },
    ])
    expect(item!.content).toContain('- big.log（10 B）——【本机绝对路径】D:\\日志\\big.log')
    expect(item!.content).toContain('- docs/f52.txt（1 B）')
    expect(item!.content).not.toContain('docs/f52.txt（1 B）——【本机绝对路径】')
  })
})

describe('附件：超限留痕（buildSkippedManifest，优化1）', () => {
  it('无条目返回 null（不占附件位）', () => {
    expect(buildSkippedManifest([])).toBeNull()
  })

  it('汇总被剔除/跳过文件为一条登记附件（名+大小）', () => {
    const item = buildSkippedManifest([
      { path: 'big.log', size: 600_000 },
      { path: 'docs/f52.txt', size: 1 },
      { path: 'third.csv', size: 1024 * 1024 },
    ])
    expect(item).not.toBeNull()
    expect(item!.filename).toBe('未上传清单.md')
    expect(item!.content).toContain('以下 3 个文件因超出限制未上传内容')
    expect(item!.content).toContain('- big.log（585.9 KB）')
    expect(item!.content).toContain('- docs/f52.txt（1 B）')
    expect(item!.content).toContain('- third.csv（1 MB）')
  })
})

describe('附件：大小格式化与引用判定（formatSize/isFileRefPayload）', () => {
  it('formatSize 分段', () => {
    expect(formatSize(999)).toBe('999 B')
    expect(formatSize(1024)).toBe('1 KB')
    expect(formatSize(1536)).toBe('1.5 KB')
    expect(formatSize(2 * 1024 * 1024)).toBe('2 MB')
    expect(formatSize(3.5 * 1024 * 1024 * 1024)).toBe('3.50 GB')
    expect(formatSize(-1)).toBe('未知大小')
  })

  it('isFileRefPayload 与目录引用互斥', () => {
    expect(isFileRefPayload({ filename: 'a.docx', content: '【文件引用】a.docx' })).toBe(true)
    expect(isFileRefPayload({ filename: 'dir/', content: '【目录引用】dir/' })).toBe(false)
    expect(isFileRefPayload({ filename: 'a.txt', content: '普通内容' })).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// 视觉轨（2026-10-17 图片附件：kind=image + dataUrl，不计文本预算）
// ---------------------------------------------------------------------------

const FAKE_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=='

/** happy-dom 解不了图：全局 Image 替身异步 onerror → compressImage 原样透传 */
function stubImageDecodeFailure() {
  class FakeImage {
    onload: (() => void) | null = null
    onerror: (() => void) | null = null
    set src(_: string) {
      queueMicrotask(() => this.onerror?.())
    }
  }
  vi.stubGlobal('Image', FakeImage)
}

describe('附件：视觉轨（isImageName/isImagePayload）', () => {
  it('图片扩展判定（大小写不敏感；非图片扩展不误入）', () => {
    expect(isImageName('截图.PNG')).toBe(true)
    expect(isImageName('p.jpeg')).toBe(true)
    expect(isImageName('p.webp')).toBe(true)
    expect(isImageName('p.bmp')).toBe(true)
    expect(isImageName('doc.pdf')).toBe(false)
    expect(isImageName('noext')).toBe(false)
  })

  it('isImagePayload：kind=image 且带 dataUrl 才算视觉条目', () => {
    expect(isImagePayload({ filename: 'p.png', content: '', kind: 'image', dataUrl: FAKE_PNG })).toBe(true)
    expect(isImagePayload({ filename: 'p.png', content: 'text' })).toBe(false)
    expect(isImagePayload({ filename: 'p.png', content: '', kind: 'image' })).toBe(false)
  })
})

describe('附件：视觉轨预筛（pickFiles）', () => {
  it('图片扩展字节预筛 15MB（超过按超限跳过；文本轨 500KB 预筛不误伤图片）', () => {
    const outcome = pickFiles(
      [
        makeSource('ok.png', 10_000_000),
        makeSource('huge.jpg', 15_000_001),
      ],
      ['ok.png', 'huge.jpg'],
    )
    expect(outcome.accepted.map((p) => p.path)).toEqual(['ok.png'])
    expect(outcome.skippedOversize).toEqual([{ path: 'huge.jpg', size: 15_000_001 }])
  })
})

describe('附件：视觉轨组装（buildAttachmentPayload 图片分支）', () => {
  it('图片 → kind=image + dataUrl 条目（content 恒空，压缩失败原样透传）', async () => {
    stubImageDecodeFailure()
    const { items, dropped } = await buildAttachmentPayload([
      { source: { name: 'p.png', size: 100, text: async () => '', dataUrl: async () => FAKE_PNG }, path: 'p.png' },
    ])
    vi.unstubAllGlobals()
    expect(dropped).toEqual([])
    expect(items).toHaveLength(1)
    expect(items[0]).toEqual({ filename: 'p.png', content: '', kind: 'image', dataUrl: FAKE_PNG })
    expect(isImagePayload(items[0])).toBe(true)
  })

  it(`超 ${ATTACH_MAX_IMAGES} 张余量记入 dropped 留痕（前 4 张保留）`, async () => {
    stubImageDecodeFailure()
    const picked = Array.from({ length: ATTACH_MAX_IMAGES + 1 }, (_, i) => ({
      source: { name: `p${i}.png`, size: 10, text: async () => '', dataUrl: async () => FAKE_PNG },
      path: `p${i}.png`,
    }))
    const { items, dropped } = await buildAttachmentPayload(picked)
    vi.unstubAllGlobals()
    expect(items).toHaveLength(ATTACH_MAX_IMAGES)
    expect(items.every((i) => i.kind === 'image')).toBe(true)
    expect(dropped).toEqual([{ path: 'p4.png', size: 10 }])
  })

  it('图片不计入文本字符预算（与文本混排互不挤占）', async () => {
    stubImageDecodeFailure()
    const { items, dropped } = await buildAttachmentPayload([
      { source: { name: 'p.png', size: 5_000_000, text: async () => '', dataUrl: async () => FAKE_PNG }, path: 'p.png' },
      makePicked('a.txt', 'x'.repeat(150_000)),
    ])
    vi.unstubAllGlobals()
    expect(dropped).toEqual([])
    expect(items.map((i) => i.filename)).toEqual(['p.png', 'a.txt'])
  })
})

describe('附件：实体上传轨（2026-10-19「只落盘给路径」）', () => {
  const okUploader = (path: string) => async (file: Blob, filename: string) => {
    void file
    return { path, filename, size: 123 }
  }

  it('有上传器：二进制文件实体上传，条目携带服务端绝对路径（isUploadedRefPayload 判真）', async () => {
    const calls: string[] = []
    const { items, dropped } = await buildAttachmentPayload(
      [makePicked('报表.docx', 'PK__garbage__', undefined, 35_000)],
      { uploader: async (file, filename) => {
          calls.push(filename)
          void file
          return { path: 'D:\\M10Agent\\uploads\\202610\\ab12cd34_报表.docx', filename, size: 35_000 }
        } },
    )
    expect(calls).toEqual(['报表.docx'])
    expect(dropped).toEqual([])
    expect(items).toHaveLength(1)
    expect(isUploadedRefPayload(items[0])).toBe(true)
    expect(items[0].content).toContain('【服务端路径】D:\\M10Agent\\uploads\\202610\\ab12cd34_报表.docx')
    expect(items[0].content).toContain('read_local_file')
    expect(items[0].content).toContain('无需向用户询问路径')
  })

  it('无上传器（缺省）：维持 2.1.41 询问路径口径（向后兼容）', async () => {
    const { items } = await buildAttachmentPayload([makePicked('a.docx', 'PK', undefined, 10)])
    expect(items).toHaveLength(1)
    expect(isUploadedRefPayload(items[0])).toBe(false)
    expect(items[0].content).toContain('请向用户询问其绝对路径')
  })

  it('上传失败（网络/闸/服务端错误）→ 回落询问路径口径，不打断整批', async () => {
    const { items } = await buildAttachmentPayload(
      [makePicked('a.pdf', '%PDF', undefined, 10), makePicked('b.md', '# ok')],
      { uploader: async () => { throw new Error('网络异常') } },
    )
    expect(items).toHaveLength(2)
    expect(isUploadedRefPayload(items[0])).toBe(false)
    expect(items[0].content).toContain('请向用户询问其绝对路径')
    expect(items[1].content).toBe('# ok')
  })

  it(`超 ${ATTACH_UPLOAD_MAX_BYTES} 字节不调上传器，直接回落`, async () => {
    let called = 0
    const { items } = await buildAttachmentPayload(
      [makePicked('huge.zip', 'PK', undefined, ATTACH_UPLOAD_MAX_BYTES + 1)],
      { uploader: async () => { called += 1; return { path: 'x', filename: 'x', size: 1 } } },
    )
    expect(called).toBe(0)
    expect(isUploadedRefPayload(items[0])).toBe(false)
  })

  it('名额用尽：maxUploads 内实体上传，超出回落询问路径', async () => {
    const { items } = await buildAttachmentPayload(
      [
        makePicked('a.docx', 'PK', undefined, 1),
        makePicked('b.docx', 'PK', undefined, 1),
        makePicked('c.docx', 'PK', undefined, 1),
      ],
      { uploader: okUploader('D:\\srv\\up'), maxUploads: 2 },
    )
    expect(items.filter(isUploadedRefPayload)).toHaveLength(2)
    expect(items.filter((i) => i.content.includes('请向用户询问其绝对路径'))).toHaveLength(1)
    expect(items.map((i) => i.filename)).toEqual(['a.docx', 'b.docx', 'c.docx'])
  })

  it('isUploadedRefPayload 与普通文件引用/目录引用互斥', () => {
    expect(isUploadedRefPayload({ filename: 'a.docx', content: '【文件引用】a.docx（1 KB，未上传内容）' })).toBe(false)
    expect(isUploadedRefPayload({ filename: 'a.docx', content: '【文件引用】a.docx——【服务端路径】D:\\x' })).toBe(true)
    expect(isUploadedRefPayload({ filename: 'dir/', content: '【目录引用】dir/' })).toBe(false)
  })
})
