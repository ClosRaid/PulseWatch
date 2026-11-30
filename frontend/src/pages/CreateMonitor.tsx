import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, getApiError } from '../services/api';
import type { MonitorCreateRequest, MonitorRead } from '../types/api';
import ErrorMessage from '../components/ErrorMessage';
import { PageHeading } from './Dashboard';

export default function CreateMonitor() {
  const [name, setName] = useState(''); const [url, setUrl] = useState('');
  const [interval, setInterval] = useState(300); const [timeout, setTimeoutValue] = useState(10); const [statusCode, setStatusCode] = useState(200);
  const [error, setError] = useState(''); const [submitting, setSubmitting] = useState(false); const navigate = useNavigate();

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setSubmitting(true);
    const payload: MonitorCreateRequest = { name: name.trim(), url: url.trim(), interval_seconds: interval, timeout_seconds: timeout, expected_status_code: statusCode };
    try { const response = await api.post<MonitorRead>('/monitors', payload); navigate(`/monitors/${response.data.id}`); }
    catch (err) { setError(getApiError(err)); }
    finally { setSubmitting(false); }
  }

  return <div className="page-stack narrow-page"><PageHeading title="Новый монитор" subtitle="Настройте проверку доступности сайта или API." />
    <div className="panel form-panel"><div className="panel-heading"><div><h2>Основные параметры</h2><p>Укажите адрес и параметры проверки</p></div></div>
      <form className="app-form" onSubmit={handleSubmit}>
        {error && <ErrorMessage>{error}</ErrorMessage>}
        <label>Название монитора<input value={name} onChange={(e) => setName(e.target.value)} placeholder="Production API" maxLength={100} required /></label>
        <label>URL для проверки<input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/health" maxLength={2048} required /><small>Поддерживаются публичные HTTP/HTTPS адреса.</small></label>
        <div className="form-grid"><label>Интервал (сек.)<input type="number" min={60} max={86400} value={interval} onChange={(e) => setInterval(Number(e.target.value))} required /><small>От 60 до 86 400 секунд</small></label><label>Таймаут (сек.)<input type="number" min={1} max={60} value={timeout} onChange={(e) => setTimeoutValue(Number(e.target.value))} required /><small>От 1 до 60 секунд</small></label></div>
        <label>Ожидаемый HTTP status code<input type="number" min={100} max={599} value={statusCode} onChange={(e) => setStatusCode(Number(e.target.value))} required /><small>От 100 до 599. По умолчанию 200.</small></label>
        <div className="form-actions"><Link className="button button-secondary" to="/dashboard">Отмена</Link><button className="button button-primary" disabled={submitting}>{submitting ? 'Создаём...' : 'Создать монитор →'}</button></div>
      </form>
    </div>
  </div>;
}
