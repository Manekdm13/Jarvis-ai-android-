import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

function router() {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

test("Education creates a weekly study plan with spaced review dates", async () => {
  const result = await router().route({
    tool: "education.create_plan",
    input: {
      goal: "Prepare for food microbiology final exam",
      currentLevel: "Intermediate",
      startDate: "2027-01-04",
      durationWeeks: 4,
      weeklyMinutes: 240,
      topics: ["Microbial growth", "Food preservation", "Pathogens", "HACCP microbiology"],
    },
  }, { grantedScopes: [], requestId: "education-plan-1" });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  if (!result.result.ok) return;
  const plan = result.result.data;
  assert.equal(plan.startDate, "2027-01-04");
  assert.equal(plan.endDate, "2027-01-31");
  assert.equal(plan.weeklyPlan.length, 4);
  assert.equal(plan.spacedReviews.length, 4);
  assert.deepEqual(plan.spacedReviews[0].reviewDates, [
    "2027-01-05", "2027-01-07", "2027-01-11", "2027-01-18",
  ]);
  for (const week of plan.weeklyPlan) {
    assert.equal(week.sessions.reduce((sum, session) => sum + session.minutes, 0), 240);
  }
  assert.equal(plan.persistence, "not_persisted");
  assert.equal(result.result.provenance.requestId, "education-plan-1");
});

test("Education rejects malformed dates, duplicate topics, out-of-range workload and extra fields", async () => {
  const base = {
    goal: "Prepare for exam",
    currentLevel: "Intermediate",
    startDate: "2027-01-04",
    durationWeeks: 4,
    weeklyMinutes: 240,
    topics: ["Topic A", "Topic B"],
  };
  for (const input of [
    { ...base, startDate: "2027-02-30" },
    { ...base, topics: ["Topic A", "topic a"] },
    { ...base, weeklyMinutes: 30 },
    { ...base, durationWeeks: 17 },
    { ...base, untrusted: true },
  ]) {
    const result = await router().route({ tool: "education.create_plan", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});

test("Education grades objective answers with points and tracks unanswered questions", async () => {
  const result = await router().route({
    tool: "education.grade_quiz",
    input: {
      questions: [
        { id: "q1", correctAnswer: "Mitochondria", points: 2 },
        { id: "q2", correctAnswer: "4", points: 3 },
        { id: "q3", correctAnswer: "Osmosis", points: 1 },
      ],
      responses: [
        { id: "q1", answer: " mitochondria " },
        { id: "q2", answer: "5" },
      ],
    },
  }, { grantedScopes: [], requestId: "education-quiz-1" });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  if (!result.result.ok) return;
  assert.equal(result.result.data.score, 2);
  assert.equal(result.result.data.maxScore, 6);
  assert.equal(result.result.data.percentage, 33.33);
  assert.deepEqual(result.result.data.correctIds, ["q1"]);
  assert.deepEqual(result.result.data.incorrectIds, ["q2"]);
  assert.deepEqual(result.result.data.unansweredIds, ["q3"]);
  assert.equal(result.result.data.gradingMode, "exact_normalized_answer_key");
  assert.equal(result.result.provenance.requestId, "education-quiz-1");
});

test("Education quiz grading rejects duplicate or unknown question IDs and extra fields", async () => {
  const base = {
    questions: [{ id: "q1", correctAnswer: "answer", points: 1 }],
    responses: [{ id: "q1", answer: "answer" }],
  };
  for (const input of [
    { ...base, questions: [...base.questions, ...base.questions] },
    { ...base, responses: [{ id: "missing", answer: "answer" }] },
    { ...base, extra: true },
    { ...base, questions: [{ ...base.questions[0], points: 0 }] },
  ]) {
    const result = await router().route({ tool: "education.grade_quiz", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});
