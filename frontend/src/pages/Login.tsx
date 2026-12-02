import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { api, getApiError, TOKEN_KEY } from '../services/api';
import { useAuth } from '../contexts/AuthContext';
import type { LoginRequest, TokenResponse } from '../types/api';
import ErrorMessage from '../components/ErrorMessage';

export default function Login() {
  const location = useLocation();
  const initialEmail = (location.state as { email?: string } | null)?.email ?? '';
  const [email, setEmail] = useState(initialEmail);
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const { refreshUser } = useAuth();
  const navigate = useNavigate();

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setSubmitting(true);
    try {
      const payload: LoginRequest = { email: email.trim(), password };
      const response = await api.post<TokenResponse>('/auth/login', payload);
      localStorage.setItem(TOKEN_KEY, response.data.access_token);
      await refreshUser();
      navigate('/dashboard');
    } catch (err) {
      localStorage.removeItem(TOKEN_KEY);
      setError(getApiError(err));
    } finally { setSubmitting(false); }
  }

  return <AuthScreen title="С возвращением" subtitle="Войдите, чтобы продолжить мониторинг.">
    <form className="auth-form" onSubmit={handleSubmit}>
      {error && <ErrorMessage>{error}</ErrorMessage>}
      <label>Email<input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" required /></label>
      <label>Пароль<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Введите пароль" required /></label>
      <button className="button button-primary button-full" disabled={submitting}>{submitting ? 'Входим...' : 'Войти'} <span>→</span></button>
    </form>
    <p className="auth-switch">Нет аккаунта? <Link to="/register">Создать аккаунт</Link></p>
  </AuthScreen>;
}

export function AuthScreen({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return <div className="auth-page"><div className="auth-brand"><span className="brand-mark">P</span>Pulse<span>Watch</span></div><div className="auth-card"><div className="auth-eyebrow">PULSEWATCH ACCOUNT</div><h1>{title}</h1><p className="muted">{subtitle}</p>{children}</div><p className="auth-footer">PulseWatch · Website monitoring</p></div>;
}
