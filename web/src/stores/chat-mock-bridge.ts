/**
 * chat mock 桥（生产构建安全）：chat.ts 对 mock 层的唯一合法入口。
 * import.meta.env.DEV 在生产构建被静态替换为 false，cache 恒 null，
 * chat-mock-dev 及其引用的整棵 mock 依赖树被摇树剔除、不入生产包。
 */
type ChatMockModule = typeof import('./chat-mock-dev')

let cache: ChatMockModule | null = null
if (import.meta.env.DEV) {
  void import('./chat-mock-dev').then((m) => {
    cache = m
  })
}

/** 已加载的 chat mock 模块；生产构建恒 null（调用方按 real 模式语义分支）。 */
export function chatMock(): ChatMockModule | null {
  return import.meta.env.DEV ? cache : null
}
