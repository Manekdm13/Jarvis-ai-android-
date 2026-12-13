import { ToolRegistry } from "./tool_registry.ts";

type StudyPlanInput = {
  goal: string;
  currentLevel: string;
  startDate: string;
  durationWeeks: number;
  weeklyMinutes: number;
  topics: string[];
};

type StudyPlanOutput = {
  goal: string;
  currentLevel: string;
  startDate: string;
  endDate: string;
  durationWeeks: number;
  weeklyMinutes: number;
  weeklyPlan: Array<{
    week: number;
    startDate: string;
    focusTopics: string[];
    sessions: Array<{ type: string; minutes: number }>;
  }>;
  spacedReviews: Array<{ topic: string; firstStudyDate: string; reviewDates: string[] }>;
  persistence: "not_persisted";
  note: string;
};

type QuizInput = {
  questions: Array<{ id: string; correctAnswer: string; points: number }>;
  responses: Array<{ id: string; answer: string }>;
};

type QuizOutput = {
  gradingMode: "exact_normalized_answer_key";
  score: number;
  maxScore: number;
  percentage: number;
  correctIds: string[];
  incorrectIds: string[];
  unansweredIds: string[];
  note: string;
};

function isoDate(value: unknown): value is string {
  return typeof value === "string" && /^\\d{4}-\\d{2}-\\d{2}$/.test(value) &&
    !Number.isNaN(Date.parse(value + "T00:00:00.000Z")) &&
    new Date(value + "T00:00:00.000Z").toISOString().slice(0, 10) === value;
}

function exactKeys(value: Record<string, unknown>, keys: string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

function validateStudyPlan(value: unknown): value is StudyPlanInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const item = value as Record<string, unknown>;
  if (!exactKeys(item, ["goal", "currentLevel", "startDate", "durationWeeks", "weeklyMinutes", "topics"])) return false;
  if (typeof item.goal !== "string" || item.goal.trim().length < 4 || item.goal.length > 240) return false;
  if (typeof item.currentLevel !== "string" || item.currentLevel.trim().length < 2 || item.currentLevel.length > 80) return false;
  if (!isoDate(item.startDate)) return false;
  if (!Number.isInteger(item.durationWeeks) || Number(item.durationWeeks) < 1 || Number(item.durationWeeks) > 16) return false;
  if (!Number.isInteger(item.weeklyMinutes) || Number(item.weeklyMinutes) < 60 || Number(item.weeklyMinutes) > 2400) return false;
  if (!Array.isArray(item.topics) || item.topics.length < 1 || item.topics.length > 16) return false;
  if (!item.topics.every((topic) => typeof topic === "string" && topic.trim().length >= 2 && topic.length <= 120)) return false;
  return new Set(item.topics.map((topic) => (topic as string).trim().toLowerCase())).size === item.topics.length;
}

function normalizeAnswer(value: string): string {
  return value.trim().replace(/\\s+/g, " ").toLocaleLowerCase();
}

function validateQuiz(value: unknown): value is QuizInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const item = value as Record<string, unknown>;
  if (!exactKeys(item, ["questions", "responses"]) ||
      !Array.isArray(item.questions) || item.questions.length < 1 || item.questions.length > 40 ||
      !Array.isArray(item.responses) || item.responses.length > 40) return false;
  const questionIds = new Set<string>();
  for (const raw of item.questions) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
    const question = raw as Record<string, unknown>;
    if (!exactKeys(question, ["id", "correctAnswer", "points"]) ||
        typeof question.id !== "string" || !/^[A-Za-z0-9_-]{1,40}$/.test(question.id) ||
        questionIds.has(question.id) ||
        typeof question.correctAnswer !== "string" || question.correctAnswer.trim().length < 1 ||
        question.correctAnswer.length > 300 ||
        !Number.isInteger(question.points) || Number(question.points) < 1 || Number(question.points) > 20) return false;
    questionIds.add(question.id);
  }
  const responseIds = new Set<string>();
  for (const raw of item.responses) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
    const response = raw as Record<string, unknown>;
    if (!exactKeys(response, ["id", "answer"]) ||
        typeof response.id !== "string" || !questionIds.has(response.id) ||
        responseIds.has(response.id) || typeof response.answer !== "string" ||
        response.answer.length > 300) return false;
    responseIds.add(response.id);
  }
  return true;
}

function addDays(date: string, days: number): string {
  const value = new Date(date + "T00:00:00.000Z");
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

function createStudyPlan(input: StudyPlanInput): StudyPlanOutput {
  const start = new Date(input.startDate + "T00:00:00.000Z");
  const topicsByWeek = Array.from({ length: input.durationWeeks }, () => [] as string[]);
  input.topics.forEach((topic, index) => {
    const week = Math.min(input.durationWeeks - 1, Math.floor(index * input.durationWeeks / input.topics.length));
    topicsByWeek[week].push(topic.trim());
  });
  const learnMinutes = Math.floor(input.weeklyMinutes * 0.5);
  const recallMinutes = Math.floor(input.weeklyMinutes * 0.25);
  const practiceMinutes = input.weeklyMinutes - learnMinutes - recallMinutes;
  const weeklyPlan = topicsByWeek.map((focusTopics, index) => {
    const weekStart = addDays(input.startDate, index * 7);
    return {
      week: index + 1,
      startDate: weekStart,
      focusTopics: focusTopics.length ? focusTopics : ["Consolidation and revision"],
      sessions: [
        { type: "Learn and build understanding", minutes: learnMinutes },
        { type: "Active recall and spaced review", minutes: recallMinutes },
        { type: "Practice and self-test", minutes: practiceMinutes },
      ],
    };
  });
  const spacedReviews = input.topics.map((topic, index) => {
    const week = Math.min(input.durationWeeks - 1, Math.floor(index * input.durationWeeks / input.topics.length));
    const firstStudyDate = addDays(input.startDate, week * 7);
    return {
      topic: topic.trim(),
      firstStudyDate,
      reviewDates: [1, 3, 7, 14].map((days) => addDays(firstStudyDate, days)),
    };
  });
  return {
    goal: input.goal.trim(),
    currentLevel: input.currentLevel.trim(),
    startDate: input.startDate,
    endDate: addDays(input.startDate, input.durationWeeks * 7 - 1),
    durationWeeks: input.durationWeeks,
    weeklyMinutes: input.weeklyMinutes,
    weeklyPlan,
    spacedReviews,
    persistence: "not_persisted",
    note: "This is a generated plan, not a saved calendar or progress record. Adjust workload to actual progress and review learning outcomes weekly.",
  };
}

function gradeQuiz(input: QuizInput): QuizOutput {
  const responses = new Map(input.responses.map((response) => [response.id, normalizeAnswer(response.answer)]));
  let score = 0;
  const maxScore = input.questions.reduce((sum, question) => sum + question.points, 0);
  const correctIds: string[] = [];
  const incorrectIds: string[] = [];
  const unansweredIds: string[] = [];
  for (const question of input.questions) {
    const answer = responses.get(question.id);
    if (answer === undefined || answer.length === 0) {
      unansweredIds.push(question.id);
    } else if (answer === normalizeAnswer(question.correctAnswer)) {
      score += question.points;
      correctIds.push(question.id);
    } else {
      incorrectIds.push(question.id);
    }
  }
  return {
    gradingMode: "exact_normalized_answer_key",
    score,
    maxScore,
    percentage: Number(((score / maxScore) * 100).toFixed(2)),
    correctIds,
    incorrectIds,
    unansweredIds,
    note: "Exact answer-key grading only. Free-form or semantically equivalent answers require a separately reviewed rubric; no learning progress is persisted by this tool.",
  };
}

export function registerEducationTools(registry: ToolRegistry): void {
  registry.register<StudyPlanInput, StudyPlanOutput>({
    name: "education.create_plan",
    version: "1.0.0",
    description: "Education specialist: create a bounded weekly study plan with learning, active-recall and practice sessions plus 1/3/7/14-day review dates. The plan is returned but not persisted or added to a calendar.",
    requiredScopes: [],
    timeoutMs: 1_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateStudyPlan,
    execute: async (input) => createStudyPlan(input),
  });
  registry.register<QuizInput, QuizOutput>({
    name: "education.grade_quiz",
    version: "1.0.0",
    description: "Education specialist: grade up to 40 objective questions against a supplied exact answer key, with per-question points and unanswered tracking. Does not semantically grade free-form answers or persist learning progress.",
    requiredScopes: [],
    timeoutMs: 1_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateQuiz,
    execute: async (input) => gradeQuiz(input),
  });
}
