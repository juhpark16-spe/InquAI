// 로그인 상태: 화면을 열 때 /api/auth/me 로 확인합니다 (토큰은 쿠키라 React가 직접 갖지 않음).
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { authApi } from "../services/api";
import type { User } from "../services/types";

interface AuthState {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  /** 직접 로그아웃해서 user 가 비었는지 (로그인 만료와 구분): 다시 로그인하면 보던 화면이 아니라 첫 화면으로 */
  loggedOut: boolean;
  setUser: (u: User) => void;   // 비밀번호 변경처럼 서버가 새 사용자 정보를 돌려줄 때
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [loggedOut, setLoggedOut] = useState(false);

  useEffect(() => {
    authApi.me().then(setUser).catch(() => setUser(null)).finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const u = await authApi.login(username, password);
    setUser(u);
    setLoggedOut(false);
    return u;
  }, []);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      // 서버 로그아웃이 실패해도(이미 만료 등) 화면에서는 로그아웃 상태로 둠
    }
    setLoggedOut(true);
    setUser(null);
  }, []);

  const value = useMemo(() => ({ user, loading, login, logout, loggedOut, setUser }), [user, loading, login, logout, loggedOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth 는 AuthProvider 안에서 써야 합니다.");
  return ctx;
}
