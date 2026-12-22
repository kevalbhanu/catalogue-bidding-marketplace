import { AgentChat } from '../components/AgentChat'

export function SearchAssistantPage() {
  return (
    <AgentChat
      agent="search"
      title="Shopping assistant"
      hint="Ask for products, comparisons or buying advice. It reads the live catalogue and cannot buy or bid for you."
    />
  )
}
