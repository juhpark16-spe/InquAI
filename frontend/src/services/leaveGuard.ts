// 화면을 옮기기 전 확인: 쓰던 답변이 있는 화면(문의 상세)이 등록해 두면, 링크가 아닌 이동(위쪽 전체 검색 등)도 먼저 물음.
// 2026-11-30 재점검: 답변을 쓰다가 전체 검색으로 다른 문의를 열면 묻지 않고 옮겨 쓰던 답변이 사라졌음.
type Guard = () => Promise<boolean>;   // true = 옮겨도 됨

let guard: Guard | null = null;

/** 등록하고, 화면을 떠날 때 풀 함수를 돌려줌 (useEffect 정리용) */
export function setLeaveGuard(fn: Guard): () => void {
  guard = fn;
  return () => { if (guard === fn) guard = null; };
}

export async function canLeave(): Promise<boolean> {
  return guard ? guard() : true;
}
