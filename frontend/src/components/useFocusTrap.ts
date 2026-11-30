// 창(모달·확인창)이 열린 동안 키보드 포커스를 창 안에 둠: 열 때 창으로 옮기고, Tab/Shift+Tab 은 창 안에서 돌고,
// 닫으면 창을 열기 전 자리로 돌려놓음. (2026-11-30 재점검: 포커스가 뒤 화면에 남아 Tab·Enter 가 뒤의 [보내기]·[승인]을 누를 수 있었음)
import { useEffect, type RefObject } from "react";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function useFocusTrap(ref: RefObject<HTMLElement | null>, active = true) {
  useEffect(() => {
    if (!active) return;
    const box = ref.current;
    if (!box) return;
    const before = document.activeElement as HTMLElement | null;
    const items = () => Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null || el === document.activeElement);
    // 창 안에 이미 포커스가 있으면(확인창이 [확인]에 둠) 그대로, 아니면 첫 칸으로
    if (!box.contains(document.activeElement)) (items()[0] ?? box).focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const list = items();
      if (list.length === 0) { e.preventDefault(); return; }
      const first = list[0], last = list[list.length - 1];
      const now = document.activeElement as HTMLElement | null;
      if (e.shiftKey && (now === first || !box.contains(now))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (now === last || !box.contains(now))) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (before && document.contains(before)) before.focus();   // 닫으면 열기 전 자리로
    };
  }, [ref, active]);
}
