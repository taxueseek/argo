/** DSH 消息边界契约：历史消息在进入 LlmRuntime 前统一补齐并校验 source。 */
export function normalizeLlmMessages(messages, selection) {
  if (!Array.isArray(messages)) return []
  return messages.map((msg) => {
    if (!msg || typeof msg !== 'object') return msg
    if (msg.source && typeof msg.source === 'object') return msg
    if (msg.role === 'assistant') {
      if (!selection?.provider || !selection?.model) {
        throw new Error('assistant history requires a resolved provider and model')
      }
      return {
        ...msg,
        source: {
          kind: 'model',
          provider: String(selection.provider),
          model: String(selection.model),
        },
      }
    }
    if (msg.role === 'user') return { ...msg, source: { kind: 'user' } }
    return msg
  })
}

export function validateMessage(msg) {
  if (!msg || typeof msg !== 'object') throw new TypeError('message must be an object')
  if (!Array.isArray(msg.content)) throw new TypeError('message.content must be an array')
  if (msg.role === 'user') {
    if (msg.source?.kind !== 'user') throw new TypeError('user message requires source.kind=user')
    return
  }
  if (msg.role === 'assistant') {
    const source = msg.source
    if (!source || source.kind !== 'model') {
      throw new TypeError('assistant message requires source.kind=model')
    }
    if (!source.provider || !source.model) {
      throw new TypeError('assistant message requires source.provider and source.model')
    }
  }
}
