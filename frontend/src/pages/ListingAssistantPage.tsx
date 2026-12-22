import { AgentChat } from '../components/AgentChat'

export function ListingAssistantPage() {
  return (
    <AgentChat
      agent="listing"
      title="Listing assistant"
      hint="Describe what you sell. It prepares a draft for you to review; nothing is saved or published."
    />
  )
}
