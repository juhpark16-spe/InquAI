// FastAPI 통신 (기획서 6장 로그인 흐름)
// - 토큰은 HttpOnly 쿠키라 React가 읽거나 저장하지 않고, 브라우저가 자동으로 보냅니다.
// - 상태를 바꾸는 요청(POST·PUT·PATCH·DELETE)에는 csrf_token 쿠키 값을 X-CSRF-Token 헤더로 붙입니다.
// - 401(로그인 만료)을 받으면 /api/auth/refresh 를 한 번 시도하고, 성공하면 원래 요청을 다시 보냅니다.
import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios";

import type {
  AgentLogPage, DraftStats, RetrainingStatus, FaqSuggestResult, ShopCustomer, ShopOrder, FaqAdmin, FaqPublic, FaqSearchTest, InquiryCreate, ResponseItem, InquiryCreated, InquiryDetail, InquiryListItem, InquiryPublic, InquiryState, Page, Role, User,
  UserDetail,
  ExchangeFee, OrderCard, RefundAccountInput, RefundPreview,
} from "./types";

export const http = axios.create({ baseURL: "/api", withCredentials: true });

const UNSAFE = new Set(["post", "put", "patch", "delete"]);

function readCookie(name: string): string | null {
  const hit = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return hit ? decodeURIComponent(hit.slice(name.length + 1)) : null;
}

http.interceptors.request.use((config) => {
  if (UNSAFE.has((config.method ?? "get").toLowerCase())) {
    const csrf = readCookie("csrf_token");          // 관리자 로그인
    if (csrf) config.headers.set("X-CSRF-Token", csrf);
    const shopCsrf = readCookie("shop_csrf");       // 고객 로그인 (쇼핑몰 연동 시연, 따로 관리)
    if (shopCsrf) config.headers.set("X-Shop-CSRF", shopCsrf);
  }
  return config;
});

// 동시에 여러 요청이 401을 받아도 refresh 는 한 번만
let refreshing: Promise<void> | null = null;
const NO_REFRESH = ["/auth/login", "/auth/refresh", "/auth/logout", "/shop/"]; // 고객 로그인은 관리자 refresh와 무관

http.interceptors.response.use(undefined, async (error: AxiosError) => {
  const config = error.config as (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined;
  const isAuthUrl = NO_REFRESH.some((u) => config?.url?.startsWith(u));
  if (error.response?.status !== 401 || !config || config._retried || isAuthUrl || !readCookie("csrf_token")) {
    throw error;
  }
  config._retried = true;
  refreshing ??= http.post("/auth/refresh").then(() => undefined).finally(() => { refreshing = null; });
  try {
    await refreshing;
  } catch (refreshError) {
    sessionExpired();
    throw refreshError;
  }
  return http(config);
});

// 로그인이 만료됨(refresh 실패): 관리 화면이면 로그인 화면으로 보내고, 다시 로그인하면 보던 화면으로 돌아옴
// (2026-11-30 점검: 로그인된 것처럼 보이는데 보내기·저장만 계속 실패했음)
let redirecting = false;
function sessionExpired() {
  const { pathname, search } = window.location;
  if (redirecting || !pathname.startsWith("/admin")) return;
  redirecting = true;
  window.location.assign(`/login?expired=1&next=${encodeURIComponent(pathname + search)}`);
}

/** 서버 오류 응답({ detail, code })을 화면에 보여 줄 문장으로 */
export function errorMessage(err: unknown, fallback = "요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."): string {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {   // 422 (형식 오류): 서버가 정한 안내 문장이 있으면 그대로 (예: 주문번호 형식)
      const own = detail.map((d) => String(d?.msg ?? "")).find((m) => m.startsWith("Value error, "));
      return own ? own.slice("Value error, ".length) : "입력 내용을 확인해 주세요.";
    }
    if (!err.response) return "서버에 연결할 수 없습니다.";
  }
  return fallback;
}

export function errorCode(err: unknown): string | undefined {
  return axios.isAxiosError(err) ? err.response?.data?.code : undefined;
}

// ---- Auth ----
export const authApi = {
  login: (username: string, password: string) =>
    http.post<{ user: User }>("/auth/login", { username, password }).then((r) => r.data.user),
  logout: () => http.post("/auth/logout"),
  me: () => http.get<User>("/auth/me").then((r) => r.data),
  changePassword: (current_password: string, new_password: string) =>
    http.post<{ user: User }>("/auth/change-password", { current_password, new_password }).then((r) => r.data.user),
};

// ---- 고객 ----
export const customerApi = {
  // 동기 방식: 분석·에이전트 처리가 끝날 때까지 기다림 (서버 제한 20초)
  create: (body: InquiryCreate) =>
    http.post<InquiryCreated>("/inquiries", body, { timeout: 30000 }).then((r) => r.data),
  lookup: (customer_email: string, password: string) =>
    http.post<{ items: InquiryPublic[]; notice: string }>("/inquiries/lookup", { customer_email, password }).then((r) => r.data),
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return http.post<{ token: string; filename: string; size: number }>("/inquiries/uploads", form).then((r) => r.data);
  },
  followUp: (customer_email: string, password: string, inquiry_number: string, content: string, attachment_tokens: string[],
    order_number?: string | null, refund_account?: RefundAccountInput | null) =>
    http.post<{ status: string; message: string }>("/inquiries/follow-up",
      { customer_email, password, inquiry_number, content, attachment_tokens, order_number: order_number || null,
        refund_account: refund_account ?? null }).then((r) => r.data),
  // 교환 배송비 결제 (상담원이 결제를 요청한 문의, 시연용 결제: backend/services/exchange_fee.py)
  payExchangeFee: (customer_email: string, password: string, inquiry_number: string, method: string) =>
    http.post<{ exchange_fee: ExchangeFee; message: string }>("/inquiries/exchange-fee", { customer_email, password, inquiry_number, method }).then((r) => r.data),
  rate: (answerId: number, inquiry_number: string, customer_email: string, password: string, helpful: boolean) =>
    http.post<{ rating: number }>(`/inquiries/answers/${answerId}/rating`, { customer_email, password, helpful },
      { params: { inquiry_number } }).then((r) => r.data),
  faqs: () => http.get<FaqPublic[]>("/public/faqs").then((r) => r.data),
  suggestFaqs: (q: string, signal?: AbortSignal) =>
    http.post<FaqPublic[]>("/public/faqs/suggest", { q }, { signal }).then((r) => r.data),   // 글을 주소에 싣지 않음 (접속 기록)
};

// ---- 문의 관리 ----
export interface InquiryFilters {
  category?: string;
  urgency?: string;
  status?: string;
  decision?: string;
  open?: string;
  overdue?: string;
  assigned_to?: string;
  recheck?: string;
  q?: string;
  sort?: "urgency" | "-created_at";
  page?: number;
  size?: number;
}

/** 알림 (🔔): 나에게 배정 · 고객 추가 문의 · 답변 기한 1시간 이내 · 고객 👎 (backend/api/notifications.py) */
export interface NotificationItem {
  kind: "assigned" | "followup" | "due_soon" | "overdue" | "bad_rating" | "recheck" | "memo";
  at: string;
  inquiry_id: number;
  inquiry_number: string;
  title: string;
  text: string;
  unread: boolean;
}

export const notificationApi = {
  list: () => http.get<{ unread: number; items: NotificationItem[] }>("/notifications").then((r) => r.data),
  seen: () => http.post("/notifications/seen").then((r) => r.data),
};

/** 자주 쓰는 답변 문구 (관리자가 '답변 문구' 화면에서 편집, backend/api/reply_templates.py) */
export interface ReplyTemplate { id: number; label: string; text: string; sort_order: number; is_active: boolean }

export const templateApi = {
  list: (all = false) => http.get<ReplyTemplate[]>("/reply-templates", { params: all ? { all: true } : {} }).then((r) => r.data),
  create: (label: string, text: string) => http.post<ReplyTemplate>("/reply-templates", { label, text }).then((r) => r.data),
  update: (id: number, body: Partial<Pick<ReplyTemplate, "label" | "text" | "is_active">>) =>
    http.patch<ReplyTemplate>(`/reply-templates/${id}`, body).then((r) => r.data),
  remove: (id: number) => http.delete(`/reply-templates/${id}`),
  reorder: (ids: number[]) => http.put<ReplyTemplate[]>("/reply-templates/order", { ids }).then((r) => r.data),
};

/** 작업 기록 (감사 로그, 관리자): 누가·언제·무엇을 (backend/api/audit_logs.py) */
export interface AuditItem {
  id: number;
  at: string;
  action: string;
  label: string;
  group: string;
  actor: { id: number | null; name: string };
  target: { type: string; id: number; label: string; link: string | null } | null;
  summary: string;
  ip: string | null;
}

export const auditApi = {
  list: (params: { group?: string; actor?: string; days?: number; page?: number }) =>
    http.get<{ items: AuditItem[]; total: number; login_failed: number; page: number; size: number; groups: string[]; range_days: number }>(
      "/audit-logs", { params: Object.fromEntries(Object.entries(params).filter(([, v]) => v !== "" && v !== undefined)) },
    ).then((r) => r.data),
};

/** 문의 상세의 바로 처리 (backend/services/order_actions.py) */
export type QuickAction = "address" | "option" | "partial_cancel" | "duplicate_cancel" | "points" | "coupon" | "return" | "exchange_fee";

export const inquiryApi = {
  action: (id: number, action: QuickAction, body: Record<string, string | number> = {}) =>
    http.post<{ ok: boolean; message: string }>(`/inquiries/${id}/actions`, { action, ...body }).then((r) => r.data),
  list: (filters: InquiryFilters) => {
    const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== "" && v !== undefined));
    return http.get<Page<InquiryListItem>>("/inquiries", { params }).then((r) => r.data);
  },
  get: (id: number) => http.get<InquiryDetail>(`/inquiries/${id}`).then((r) => r.data),
  // 배정: 관리자는 누구에게나, 상담원은 [내가 맡기](미배정) · [넘기기](인계 메모 필수)
  assign: (id: number, assigned_to: number | null, memo?: string) =>
    http.patch<InquiryState>(`/inquiries/${id}/assign`, { assigned_to, memo: memo || null }).then((r) => r.data),
  // 답변 없이 완료할 때는 사유 (고객 화면에 '종료됨'과 함께)
  setStatus: (id: number, status: string, reason?: string) =>
    http.patch<InquiryState>(`/inquiries/${id}/status`, { status, reason: reason || null }).then((r) => r.data),
  staff: () => http.get<User[]>("/admin/staff").then((r) => r.data),
  // 분류 결과 수정 (재학습 데이터): 바꿀 것만 보냄
  correctAnalysis: (id: number, body: { category?: string; sentiment?: string }) =>
    http.patch(`/inquiries/${id}/analysis`, body).then((r) => r.data),
  addNote: (id: number, text: string) => http.post(`/inquiries/${id}/notes`, { text }).then((r) => r.data),
  attachmentUrl: (inquiryId: number, attachmentId: number) => `/api/inquiries/${inquiryId}/attachments/${attachmentId}`,
  // 처리 대기열(미처리, 긴급도 → 오래된 순)에서 이전·다음 문의
  queue: (id: number) =>
    http.get<{ total: number; position: number | null; prev_id: number | null; next_id: number | null }>(`/inquiries/${id}/queue`)
      .then((r) => r.data),
  // 티켓 승인·반려 (취소 승인은 출고 전 주문만 → 주문 취소). 반려는 사유 필수
  // waiveReturnFee: 반품 승인 때 검수 결과 불량 → 단순 변심 왕복 배송비를 빼지 않고 전액 환불
  decideTicket: (ticketId: number, status: "승인" | "반려", memo?: string, waiveReturnFee = false) =>
    http.patch(`/tickets/${ticketId}`, { status, memo: memo || null, waive_return_fee: waiveReturnFee }).then((r) => r.data),
  // 환불 계좌 전체 번호 (무통장입금 환불 처리용, 볼 때마다 작업 기록)
  refundAccount: (id: number) =>
    http.get<{ bank: string; holder: string; number: string; registered_at: string }>(`/inquiries/${id}/refund-account`).then((r) => r.data),
  // 주문번호 입력·변경 (고객이 빠뜨렸거나 잘못 적었을 때, 없는 주문이면 409)
  setOrderNumber: (id: number, order_number: string | null) =>
    http.patch<{ order_number: string | null }>(`/inquiries/${id}/order-number`, { order_number }).then((r) => r.data),
  // 확인 후 다시 안내 표시: 정하기·바꾸기 / 답변 없이 풀기 (다음 답변을 보내면 자동으로 풀림)
  clearRecheck: (id: number) => http.delete(`/inquiries/${id}/recheck`).then((r) => r.data),
};

/** 답변을 보내면서 남기는 '확인 후 다시 안내' (확인할 내용 + 다시 안내할 기한, ISO 시각) */
export interface RecheckInput {
  note: string;
  due_at: string;
}

// ---- 답변 (상담원 직접 작성·초안 수정·발송) ----
export const responseApi = {
  create: (inquiryId: number, text: string, send: boolean, recheck?: RecheckInput | null) =>
    http.post<ResponseItem>(`/inquiries/${inquiryId}/responses`, { text, send, recheck: send ? recheck ?? null : null })
      .then((r) => r.data),
  // base: 화면이 불러온 초안 글. 그 사이 다른 상담원이 고쳤으면 409 STALE (덮어쓰려면 base 없이)
  update: (id: number, text: string, base?: string | null) =>
    http.put<ResponseItem>(`/responses/${id}`, { text, base: base ?? null }).then((r) => r.data),
  approve: (id: number, text?: string, recheck?: RecheckInput | null, base?: string | null) =>
    http.post<ResponseItem>(`/responses/${id}/approve`, text === undefined ? undefined : { text, recheck: recheck ?? null, base: base ?? null })
      .then((r) => r.data),
  // AI 초안 만들기: 보내지 않은 초안 자리에 씀. 상담원이 고친 초안이 있으면 replace=true 일 때만 바꿈 (아니면 409)
  draft: (inquiryId: number, replace = false, instruction?: string) =>
    http.post<ResponseItem>(`/inquiries/${inquiryId}/draft`, { replace, instruction: instruction?.trim() || null }, { timeout: 30000 })
      .then((r) => r.data),
};

// ---- 대시보드 통계 (관리자) ----
export interface StatsSummary {
  range: { from: string; to: string; days: number };
  kpi: { total: number; today: number | null; auto_rate: number | null; approval_without_edit_rate: number | null };
  previous: { from: string; to: string; total: number; auto_rate: number | null; avg_latency_ms: number | null }; // 바로 앞 같은 길이 기간
  now: { open: number; urgent_open: number; review_waiting: number; unassigned_open: number; overdue_open: number; pending_tickets?: number };
  ratings: Record<"ai" | "agent", { up: number; down: number; satisfaction: number | null }>;
  daily: { date: string; total: number; open: number; done: number; auto: number; by_category: Record<string, number> }[];
  by_status: Record<string, number>;
  by_category: Record<string, number>;
  by_urgency: Record<string, number>;
  by_decision: Record<string, number>;
  by_decided_by: Record<string, number>;
  ai: { avg_latency_ms: number | null; low_confidence: number; llm_calls: number; tokens: { input: number; output: number }; errors: number; draft_failures: number;
    corrections: { category: number; sentiment: number; by_category: Record<string, number> } };
  staff: { id: number; display_name: string; role: string; open: number; urgent_open: number }[];
}

export function kstDate(offsetDays = 0): string {
  const d = new Date(Date.now() + 9 * 3600 * 1000 - offsetDays * 86400 * 1000);
  return d.toISOString().slice(0, 10);
}


export const statsApi = {
  summary: (days: number) =>
    http.get<StatsSummary>("/stats/summary", { params: { from: kstDate(days - 1), to: kstDate(0) } }).then((r) => r.data),
  priorities: (limit = 5) => http.get<Priorities>("/stats/priorities", { params: { limit } }).then((r) => r.data),
  products: (days: number, limit = 5) =>
    http.get<ProductStats>("/stats/products", { params: { from: kstDate(days - 1), to: kstDate(0), limit } }).then((r) => r.data),
  drafts: (days: number, examples = 6) =>
    http.get<DraftStats>("/stats/drafts", { params: { from: kstDate(days - 1), to: kstDate(0), examples } }).then((r) => r.data),
};

/** 대시보드 '지금 할 일': 가장 급한 문의(처리 대기열 첫 문의) + 기한이 남은 미처리 문의 (기한 가까운 순) */
export interface PriorityItem {
  id: number;
  inquiry_number: string;
  title: string;
  customer_name: string;
  preview: string;
  status: string;
  category: string | null;
  urgency: string | null;
  assigned_to: string | null;
  created_at: string;
  due_at: string;
  overdue: boolean;
}

export interface Priorities {
  open: number;
  next: PriorityItem | null;
  due_soon: PriorityItem[];
  // 확인 후 다시 안내할 문의 (다시 안내 기한 가까운 순)
  rechecks: (PriorityItem & { recheck_note: string; recheck_due_at: string; recheck_overdue: boolean })[];
  recheck_total: number;
}

/** 상품별 문의 (주문에 연결된 문의만, 옵션이 달라도 같은 상품으로 묶음) */
export interface ProductStats {
  range: { from: string; to: string };
  total: number;
  linked: number;
  products: number;
  items: {
    product: string; count: number; by_category: Record<string, number>; top_category: string | null;
    negative: number; auto: number; hint: string | null;
    examples: { inquiry_id: number; inquiry_number: string; title: string; category: string | null }[];
  }[];
}

// ---- 계정 관리 (관리자) ----
export const userApi = {
  list: () => http.get<UserDetail[]>("/admin/users").then((r) => r.data),
  create: (body: { username: string; display_name: string; role: Role; password: string; categories: string[] }) =>
    http.post<UserDetail>("/admin/users", body).then((r) => r.data),
  update: (id: number, body: Partial<Pick<UserDetail, "display_name" | "role" | "is_active" | "categories">>) =>
    http.patch<UserDetail>(`/admin/users/${id}`, body).then((r) => r.data),
  resetPassword: (id: number, password: string) =>
    http.post<UserDetail>(`/admin/users/${id}/reset-password`, { password }).then((r) => r.data),
};

// ---- FAQ 관리 (관리자) ----
export interface FaqInput { category: string; question: string; answer: string }
export const faqApi = {
  list: () => http.get<FaqAdmin[]>("/faqs").then((r) => r.data),
  create: (body: FaqInput & { code?: string }) => http.post<FaqAdmin>("/faqs", body).then((r) => r.data),
  update: (id: number, body: FaqInput & { is_active: boolean }) => http.put<FaqAdmin>(`/faqs/${id}`, body).then((r) => r.data),
  deactivate: (id: number) => http.delete<FaqAdmin>(`/faqs/${id}`).then((r) => r.data),
  searchTest: (q: string) => http.get<FaqSearchTest>("/faqs/search-test", { params: { q } }).then((r) => r.data),
  // AI가 자동 답변하지 못한 비슷한 문의 묶음 → FAQ 초안 (LLM 호출이라 최대 수십 초)
  suggestions: (days = 30) => http.post<FaqSuggestResult>("/faqs/suggestions", { days }, { timeout: 90000 }).then((r) => r.data),
};

// ---- AI 실행 로그 (관리자 전체, 상담원은 배정된 문의만) ----
export interface AgentLogFilters {
  decision?: string; decided_by?: string; selected_tool?: string; tool_success?: string; problem?: string;
  inquiry_id?: number; from?: string; to?: string; page?: number; size?: number;
}
export const agentLogApi = {
  list: (filters: AgentLogFilters) => http.get<AgentLogPage>("/admin/agent-logs", { params: filters }).then((r) => r.data),
};

// ---- 쇼핑몰 로그인 연동 (고객, 시연용): 관리자 로그인과 쿠키를 따로 씀 ----
export const shopApi = {
  login: (email: string, password: string) => http.post<ShopCustomer>("/shop/login", { email, password }).then((r) => r.data),
  logout: () => http.post("/shop/logout"),
  me: () => http.get<ShopCustomer>("/shop/me").then((r) => r.data),
  orders: () => http.get<ShopOrder[]>("/shop/orders").then((r) => r.data),
  inquiries: () => http.get<{ items: InquiryPublic[]; notice: string }>("/shop/inquiries").then((r) => r.data),
  followUp: (inquiry_number: string, content: string, attachment_tokens: string[], order_number?: string | null,
    refund_account?: RefundAccountInput | null) =>
    http.post<{ status: string; message: string }>(`/shop/inquiries/${inquiry_number}/follow-up`,
      { content, attachment_tokens, order_number: order_number || null, refund_account: refund_account ?? null }).then((r) => r.data),
  refundPreview: (order_number: string) => http.get<RefundPreview>(`/shop/orders/${order_number}/refund-preview`).then((r) => r.data),
  payExchangeFee: (inquiry_number: string, method: string) =>
    http.post<{ exchange_fee: ExchangeFee; message: string }>(`/shop/inquiries/${inquiry_number}/exchange-fee`, { method }).then((r) => r.data),
  rate: (answerId: number, inquiry_number: string, helpful: boolean) =>
    http.post<{ rating: number }>(`/shop/answers/${answerId}/rating`, { helpful }, { params: { inquiry_number } }).then((r) => r.data),
};

// ---- 재학습 현황 (관리자) ----
export const retrainingApi = {
  status: () => http.get<RetrainingStatus>("/admin/retraining").then((r) => r.data),
};

/** 취소·교환·반품 요청(티켓) · 주문·배송 · 고객 조회 · 재고 현황 (조회 전용, backend/api/tickets.py · customers.py) */
/** 환불 진행 (승인 뒤 결제 내역의 환불·승인 취소 줄) */
export interface RefundRow {
  id: number; kind: string; status: string; amount: number; method: string | null; at: string; memo: string | null; overdue: boolean;
  order: { order_number: string; product_name: string; amount: number; order_status: string };
  customer_name: string | null; inquiry: { id: number; inquiry_number: string } | null;
}

export interface TicketRow {
  id: number; ticket_type: string; status: string; reason: string; memo: string | null;
  created_at: string; handled_at: string | null; handled_by: string | null;
  inquiry: { id: number; inquiry_number: string; title: string; customer_name: string; status: string; assigned_to: string | null };
  order: { order_number: string; product_name: string; amount: number; order_status: string; shipping_status: string | null } | null;
}
/** 주문·배송 (조회 전용, backend/api/customers.py list_orders) */
export interface OrderRow {
  order_number: string; product_name: string; amount: number; quantity: number; order_status: string; shipping_status: string | null;
  carrier: string | null; tracking_number: string | null; ordered_at: string; delivered_at: string | null;
  delayed: boolean; returning: boolean; picked_up: boolean; customer: { id: number; name: string };
  inquiries: number; latest_inquiry: { id: number; inquiry_number: string; status: string } | null;
}

export interface CustomerRow {
  id: number; name: string; email: string; phone: string | null; member: boolean;
  orders: number; last_order_at: string | null; inquiries: number; open_inquiries: number;
}
export interface CustomerDetail {
  id: number; name: string; email: string; phone: string | null; member: boolean; since: string;
  points_balance: number | null; points_pending: number;
  point_history: { at: string; amount: number; reason: string; status: string; order_number: string | null }[];
  coupons: { name: string; benefit: string; min_amount: number; expires_at: string; used_at: string | null; state: string }[];
  negative_ratings: number; negative_inquiries: number; inquiry_total: number;
  orders: OrderCard[];
  inquiries: { id: number; inquiry_number: string; title: string; status: string; order_number: string | null; created_at: string; assigned_to: string | null }[];
}
export interface StockOption { option: string; stock: number; sold_out: boolean; low: boolean; restock_at: string | null }

const clean = (params: Record<string, string | number | undefined>) =>
  Object.fromEntries(Object.entries(params).filter(([, v]) => v !== "" && v !== undefined));

export const opsApi = {
  tickets: (params: { status?: string; ticket_type?: string; page?: number }) =>
    http.get<{ items: TicketRow[]; total: number; counts: Record<string, number>; page: number; size: number }>(
      "/tickets", { params: clean(params) }).then((r) => r.data),
  refunds: (params: { state?: string; page?: number }) =>
    http.get<{ items: RefundRow[]; total: number; page: number; size: number;
      summary: { pending: number; pending_amount: number; overdue: number; done: number } }>(
      "/tickets/refunds", { params: clean(params) }).then((r) => r.data),
  customers: (params: { q?: string; page?: number }) =>
    http.get<{ items: CustomerRow[]; total: number; page: number; size: number }>("/customers", { params: clean(params) }).then((r) => r.data),
  customer: (id: number) => http.get<CustomerDetail>(`/customers/${id}`).then((r) => r.data),
  orders: (params: { q?: string; group?: string; page?: number }) =>
    http.get<{ items: OrderRow[]; total: number; counts: Record<string, number>; page: number; size: number; delay_days: number }>(
      "/orders", { params: clean(params) }).then((r) => r.data),
  order: (orderNumber: string) =>
    http.get<{ order: OrderCard; customer: { id: number; name: string; member: boolean };
      inquiries: { id: number; inquiry_number: string; title: string; status: string; created_at: string; assigned_to: string | null }[] }>(
      `/orders/${encodeURIComponent(orderNumber)}`).then((r) => r.data),
  inventory: (params: { only?: string; q?: string }) =>
    http.get<{ products: { product: string; options: StockOption[] }[]; summary: { options: number; sold_out: number; low: number }; low_stock: number }>(
      "/inventory", { params: clean(params) }).then((r) => r.data),
};
