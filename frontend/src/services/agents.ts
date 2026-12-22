import type { AgentReply } from '../types/agents'
import { api } from './api'

// Only the message and the conversation id are sent; the server decides everything else.
export async function sendAgentMessage(
  agent: 'search' | 'listing',
  message: string,
  threadId: string | null,
): Promise<AgentReply> {
  const body = { message, ...(threadId ? { thread_id: threadId } : {}) }
  return (await api.post<AgentReply>(`/agents/${agent}/chat`, body)).data
}
