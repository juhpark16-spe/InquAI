// 관리자·상담원 로그인 (/login). 실패·잠금 메시지는 서버가 준 문장을 그대로 보여 줍니다.
import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "../../auth/AuthProvider";
import { Alert, Button, Card, Field, Input, Spinner, formatDate } from "../../components/ui";
import { errorCode, errorMessage } from "../../services/api";
import axios from "axios";

export default function LoginPage() {
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // 돌아갈 화면: 보호된 화면에서 온 state, 또는 로그인 만료로 온 ?next= (관리 화면 주소만 받음 → 다른 사이트로 보내지 않게)
  const query = new URLSearchParams(location.search);
  const next = query.get("next");
  const expired = query.get("expired") === "1";
  const from = (location.state as { from?: string } | null)?.from
    ?? (next && next.startsWith("/admin") && !next.startsWith("//") ? next : "/admin");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  if (user) return <Navigate to={from} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await login(username.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      let msg = errorMessage(err);
      if (errorCode(err) === "ACCOUNT_LOCKED" && axios.isAxiosError(err) && err.response?.data?.locked_until) {
        msg += ` (해제 시각: ${formatDate(err.response.data.locked_until)})`;
      }
      setError(msg);
      setPassword("");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-6 px-4">
      <div className="text-center">
        <span className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-pink text-xl font-bold text-white" aria-hidden>Q</span>
        <h1 className="display text-4xl">InquAI 관리</h1>
        <p className="mt-2 text-sm text-muted">관리자·상담원 전용</p>
      </div>
      <Card className="w-full max-w-sm" title="로그인">
        <form onSubmit={submit} className="space-y-4">
          <Field label="아이디">
            <Input required autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
          </Field>
          <Field label="비밀번호">
            <Input required type="password" autoComplete="current-password" value={password}
              onChange={(e) => setPassword(e.target.value)} />
          </Field>
          {expired && !error && <Alert kind="info">로그인이 만료됐어요. 다시 로그인하면 보던 화면으로 돌아가요.</Alert>}
          {error && <Alert>{error}</Alert>}
          <Button type="submit" disabled={loading} className="w-full">{loading ? <Spinner /> : "로그인"}</Button>
        </form>
      </Card>
    </div>
  );
}
