import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, getApiError } from '../services/api';
import type { RegisterRequest, UserRead } from '../types/api';
import ErrorMessage from '../components/ErrorMessage';
import { AuthScreen } from './Login';

export default function Register() {
  const [email, setEmail] = useState(''); const [password, setPassword] = useState(''); const [confirm, setConfirm] = useState('');
  const [error, setError] = useState(''); const [submitting, setSubmitting] = useState(false); const [createdEmail, setCreatedEmail] = useState('');
  const navigate = useNavigate();

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError('');
    if (password.length < 8) { setError('Пароль должен содержать минимум 8 символов.'); return; }
    if (password !== confirm) { setError('Пароли не совпадают.'); return; }
    setSubmitting(true);
    try {
      const payload: RegisterRequest = { email: email.trim(), password };
      const response = await api.post<UserRead>('/auth/register', payload);
      setCreatedEmail(response.data.email);
    } catch (err) { setError(getApiError(err)); }
    finally { setSubmitting(false); }
  }

  if (createdEmail) return <AuthScreen title="Аккаунт создан" subtitle={`Пользователь ${createdEmail} успешно зарегистрирован.`}>
    <div className="success-panel"><span className="success-icon">✓</span><p>Теперь войдите с тем же email и паролем.</p></div>
    <button className="button button-primary button-full" onClick={() => navigate('/login', { state: { email: createdEmail } })}>Перейти ко входу →</button>
  </AuthScreen>;

  return <AuthScreen title="Создать аккаунт" subtitle="Зарегистрируйтесь, чтобы начать мониторинг.">
    <form className="auth-form" onSubmit={handleSubmit}>
      {error && <ErrorMessage>{error}</ErrorMessage>}
      <label>Email<input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" required /></label>
      <label>Пароль<input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Минимум 8 символов" minLength={8} maxLength={128} required /></label>
      <label>Повторите пароль<input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="Повторите пароль" required /></label>
      <button className="button button-primary button-full" disabled={submitting}>{submitting ? 'Создаём аккаунт...' : 'Зарегистрироваться'} <span>→</span></button>
    </form>
    <p className="auth-switch">Уже есть аккаунт? <Link to="/login">Войти</Link></p>
  </AuthScreen>;
}
