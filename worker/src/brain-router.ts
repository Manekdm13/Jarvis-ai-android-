export type BrainRisk = "routine" | "read_only" | "consequential";
export type BrainFreshness = "none" | "current" | "time_sensitive";

export interface BrainRoute {
  primary: string;
  supporting: string[];
  requiresFreshData: boolean;
  freshness: BrainFreshness;
  risk: BrainRisk;
  multiDomain: boolean;
}

const DOMAIN_TERMS: Record<string, string[]> = {
  scholarships: ["scholarship", "fully funded", "stipendium", "erasmus", "mext", "gks", "admission deadline", "university application"],
  food: ["haccp", "ccp", "food safety", "food science", "food technology", "shelf life", "food processing", "food formulation", "microbiology", "food quality"],
  finance: ["stock", "shares", "portfolio", "investment", "market price", "company valuation", "forex", "exchange rate", "crypto", "financial statement"],
  health: ["symptom", "diagnosis", "medicine", "medication", "blood test", "lab result", "disease", "medical", "doctor", "health"],
  fitness: ["workout", "exercise", "fitness", "calorie", "nutrition plan", "protein intake", "training plan", "recovery"],
  education: ["teach me", "lesson", "quiz me", "study plan", "learn", "explain this concept", "curriculum", "tutor"],
  developer: ["code", "debug", "repository", "github", "pull request", "build error", "unit test", "programming", "implement feature"],
  productivity: ["reminder", "calendar", "schedule", "to-do", "task list", "organize my week"],
  communication: ["whatsapp", "instagram message", "send a message", "email draft", "reply to", "social post"],
  library: ["uploaded file", "my document", "pdf", "gallery", "photo", "attachment", "scan this"],
  security: ["permission", "privacy", "security", "malware", "secure storage", "data breach"],
  research: ["research", "latest studies", "scientific paper", "find sources", "compare sources", "citation", "browse the web"],
  phone: ["open settings", "on my phone", "phone control", "tap", "type into app", "navigate app"],
  improvement: ["jarvis improve", "self improve", "improve yourself", "improve jarvis", "fix your own code"],
  agent: ["multi-step task", "execute this plan", "work autonomously", "complete this task"],
  tools: ["calculate", "convert units", "search the internet", "use a tool"],
};

const CURRENT_TERMS = ["latest", "current", "today", "right now", "this week", "this month", "live", "recent", "price", "weather", "exchange rate", "deadline", "open now"];
const TIME_SENSITIVE_TERMS = ["today", "tonight", "right now", "open now", "deadline", "expires", "this afternoon", "this evening"];
const CONSEQUENTIAL_TERMS = ["send ", "submit ", "publish ", "delete ", "buy ", "purchase ", "pay ", "transfer ", "withdraw ", "install ", "grant permission", "change password", "change security", "share my ", "post this"];

function containsAny(text: string, terms: string[]): boolean {
  return terms.some(term => text.includes(term));
}

/** Deterministic, testable first-pass router; model reasoning remains responsible for nuance. */
export function routeBrainIntent(message: string, explicitSpecialist?: string | null): BrainRoute {
  const text = message.toLocaleLowerCase().replace(/\s+/g, " ").trim();
  const scores = Object.entries(DOMAIN_TERMS)
    .map(([id, terms]) => ({ id, score: terms.reduce((sum, term) => sum + (text.includes(term) ? (term.includes(" ") ? 2 : 1) : 0), 0) }))
    .filter(item => item.score > 0)
    .sort((a, b) => b.score - a.score || a.id.localeCompare(b.id));

  const primary = explicitSpecialist || scores[0]?.id || "knowledge";
  const supporting = scores.map(item => item.id).filter(id => id !== primary && itemScore(scores, id) >= 2).slice(0, 2);
  const freshness: BrainFreshness = containsAny(text, TIME_SENSITIVE_TERMS)
    ? "time_sensitive"
    : containsAny(text, CURRENT_TERMS) ? "current" : "none";
  const risk: BrainRisk = containsAny(text, CONSEQUENTIAL_TERMS) ? "consequential"
    : freshness !== "none" || primary === "research" ? "read_only" : "routine";
  return {
    primary,
    supporting,
    requiresFreshData: freshness !== "none",
    freshness,
    risk,
    multiDomain: supporting.length > 0,
  };
}

function itemScore(scores: Array<{ id: string; score: number }>, id: string): number {
  return scores.find(item => item.id === id)?.score ?? 0;
}
