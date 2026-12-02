import axios from 'axios';

export const TOKEN_KEY = 'pulsewatch_access_token';

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1',
  headers: { 'Content-Type': 'application/json' },
  timeout: 15000,
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

export function getApiError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join('. ');
    if (!error.response) return 'Не удалось связаться с сервером. Проверьте подключение и адрес API.';
    if (error.response.status === 401) return 'Неверный email или пароль либо закончилась сессия.';
    return `Ошибка сервера (${error.response.status}). Попробуйте ещё раз.`;
  }
  return 'Произошла непредвиденная ошибка.';
}
