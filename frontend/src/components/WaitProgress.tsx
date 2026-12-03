import { useEffect, useState } from "react";
import { Spinner } from "./ui";

/**
 * 문의 등록 후 기다리는 동안 AI 처리 단계를 체크리스트로 보여 줌 (2026-12-03).
 *
 * 서버가 단계마다 알려 주는 것이 아니라, 실제로 잰 평균 시간(docs/agent_eval.md 효과 지표: 자동 답변 대기 평균 약 8초,
 * 판단 약 3초 · 답변 약 3.5초)에 맞춰 차례로 체크하는 '예상 진행'입니다. 서버 응답이 오면 화면이 결과로 바뀌어 바로 끝남.
 * 사람에게 넘기는 문의(긴급·확신 낮음)는 판단 단계 전에 접수되어 목록이 중간에서 끝납니다.
 * 실제 진행을 서버에서 받으려면 처리 대기열·SSE가 필요 (docs/production.md 4장).
 */
export const WAIT_STEPS: { label: string; startsAt: number }[] = [
  { label: "문의 내용 확인 (유형·감정·긴급도)", startsAt: 0 },
  { label: "관련 FAQ 찾기", startsAt: 0.8 },
  { label: "답할 수 있는 문의인지 판단", startsAt: 1.6 },
  { label: "FAQ를 근거로 답변 작성", startsAt: 4.8 },
  { label: "답변 검사 (확정 표현·개인정보)", startsAt: 8.3 },
];

/** 지난 시간(초)으로 지금 진행 중인 단계 번호. 마지막 단계는 응답이 올 때까지 진행 중으로 둠 */
export function activeStep(elapsed: number): number {
  let i = 0;
  WAIT_STEPS.forEach((s, k) => { if (elapsed >= s.startsAt) i = k; });
  return i;
}

export default function WaitProgress() {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const timer = setInterval(() => setElapsed((performance.now() - start) / 1000), 200);
    return () => clearInterval(timer);
  }, []);
  const now = activeStep(elapsed);
  return (
    <div className="rounded-lg border border-primary/20 bg-primary-soft/50 px-4 py-3" role="status" aria-live="polite">
      <p className="mb-2 text-sm font-medium text-ink">AI가 문의를 처리하고 있어요</p>
      <ol className="space-y-1.5">
        {WAIT_STEPS.map((s, i) => {
          const done = i < now, active = i === now;
          return (
            <li key={s.label} className={`flex items-center gap-2 text-sm ${done ? "text-slate-500" : active ? "font-medium text-primary" : "text-slate-400"}`}>
              <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center">
                {done ? <span className="text-emerald-600" aria-hidden>✓</span>
                  : active ? <Spinner />
                    : <span className="h-1.5 w-1.5 rounded-full bg-slate-300" aria-hidden />}
              </span>
              <span>{s.label}{done ? <span className="sr-only"> (완료)</span> : active ? <span className="sr-only"> (진행 중)</span> : null}</span>
            </li>
          );
        })}
      </ol>
      <p className="mt-2 text-xs text-slate-500">
        검사를 통과한 답변만 보여 드려요. 담당자 확인이 필요한 문의는 중간에 바로 접수돼요.
      </p>
    </div>
  );
}
