import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, getApiError } from '../services/api';
import type { MonitorCheckRead, MonitorChecksPage, MonitorRead, MonitorStatsRead } from '../types/api';
import Loading from '../components/Loading';
import ErrorMessage from '../components/ErrorMessage';
import StatusBadge from '../components/StatusBadge';
import { formatDate, Metric, PageHeading } from './Dashboard';

export default function MonitorDetails() {
  const { id = '' } = useParams(); const navigate = useNavigate();
  const [monitor, setMonitor] = useState<MonitorRead | null>(null); const [stats, setStats] = useState<MonitorStatsRead | null>(null);
  const [checks, setChecks] = useState<MonitorCheckRead[]>([]); const [loading, setLoading] = useState(true); const [error, setError] = useState(''); const [checking, setChecking] = useState(false); const [deleting, setDeleting] = useState(false);
  const [historyLimit, setHistoryLimit] = useState(50); const [historyOffset, setHistoryOffset] = useState(0); const [historyOrder, setHistoryOrder] = useState<'asc' | 'desc'>('desc'); const [historyLoading, setHistoryLoading] = useState(false); const [historyTotal, setHistoryTotal] = useState(0);
  const load = useCallback(async () => {
    const [monitorResult, statsResult, checksResult] = await Promise.all([
      api.get<MonitorRead>(`/monitors/${id}`), api.get<MonitorStatsRead>(`/monitors/${id}/stats`), api.get<MonitorChecksPage>(`/monitors/${id}/checks?limit=50&order=desc`),
    ]);
    setMonitor(monitorResult.data); setStats(statsResult.data); setChecks(checksResult.data.items); setHistoryTotal(checksResult.data.total);
  }, [id]);
  useEffect(() => { load().catch((err) => setError(getApiError(err))).finally(() => setLoading(false)); }, [load]);

  async function requestChecks() {
    setHistoryLoading(true); setError('');
    try {
      const response = await api.post<MonitorChecksPage>(`/monitors/${id}/checks`, null, { params: { limit: historyLimit, offset: historyOffset, order: historyOrder } });
      setChecks(response.data.items); setHistoryTotal(response.data.total);
    } catch (err) { setError(getApiError(err)); } finally { setHistoryLoading(false); }
  }

  async function runCheck() { setChecking(true); setError(''); try { await api.post(`/monitors/${id}/check`); await load(); } catch (err) { setError(getApiError(err)); } finally { setChecking(false); } }
  async function removeMonitor() { if (!window.confirm('Удалить этот монитор и историю его проверок?')) return; setDeleting(true); try { await api.delete(`/monitors/${id}`); navigate('/dashboard'); } catch (err) { setError(getApiError(err)); setDeleting(false); } }

  if (loading) return <Loading label="Загружаем монитор..." />;
  if (error && !monitor) return <div className="page-stack"><ErrorMessage>{error}</ErrorMessage><Link to="/dashboard" className="button button-secondary">← К обзору</Link></div>;
  if (!monitor || !stats) return <ErrorMessage>Не удалось загрузить данные монитора.</ErrorMessage>;
  const chartChecks = [...checks].filter((item) => item.response_time_ms != null).reverse();
  return <div className="page-stack">
    <div className="breadcrumbs"><Link to="/dashboard">Обзор</Link><span>/</span>{monitor.name}</div>
    <PageHeading title={monitor.name} subtitle={monitor.url}><div className="heading-actions"><button className="button button-secondary" onClick={runCheck} disabled={checking}>{checking ? 'Проверяем...' : '↻ Проверить сейчас'}</button><button className="button button-danger" onClick={removeMonitor} disabled={deleting}>{deleting ? 'Удаление...' : 'Удалить'}</button></div></PageHeading>
    {error && <ErrorMessage>{error}</ErrorMessage>}
    <section className="details-overview"><div className="detail-status-card"><span className="detail-label">ТЕКУЩИЙ СТАТУС</span><StatusBadge status={stats.current_status} /><p>{stats.last_checked_at ? `Последняя проверка: ${formatDate(stats.last_checked_at)}` : 'Проверки ещё не выполнялись'}</p></div><Metric label="Среднее время ответа" value={stats.average_response_time_ms == null ? '—' : `${Math.round(stats.average_response_time_ms)} ms`} icon="◷" detail="За всю историю" /><Metric label="Uptime" value={`${stats.uptime_percentage.toFixed(2)}%`} icon="↗" detail={`${stats.up_checks} успешных проверок`} tone="good" /><Metric label="Всего проверок" value={stats.total_checks} icon="▤" detail={`${stats.down_checks} неудачных`} /></section>
    <section className="panel"><div className="panel-heading"><div><h2>Время ответа</h2><p>История последних {chartChecks.length} проверок с измеренным временем ответа</p></div></div>{chartChecks.length === 0 ? <div className="empty-inline">Недостаточно данных для графика. Выполните проверку, чтобы получить первую точку.</div> : <ResponseChart checks={chartChecks} />}</section>
    <section className="panel"><div className="panel-heading"><div><h2>История проверок</h2><p>Получение истории через POST /monitors/{'{monitor_id}'}/checks</p></div><span className="count-pill">{historyTotal} всего</span></div><div className="history-query-controls"><label>Limit<input type="number" min={1} max={100} value={historyLimit} onChange={(event) => setHistoryLimit(Math.min(100, Math.max(1, Number(event.target.value) || 1)))} /></label><label>Offset<input type="number" min={0} value={historyOffset} onChange={(event) => setHistoryOffset(Math.max(0, Number(event.target.value) || 0))} /></label><label>Order<select value={historyOrder} onChange={(event) => setHistoryOrder(event.target.value as 'asc' | 'desc')}><option value="desc">desc</option><option value="asc">asc</option></select></label><button className="button button-secondary" onClick={requestChecks} disabled={historyLoading}>{historyLoading ? 'Загрузка...' : 'Получить проверки'}</button></div>{checks.length === 0 ? <div className="empty-inline">История проверок пока пуста.</div> : <div className="table-wrap"><table><thead><tr><th>ВРЕМЯ</th><th>СТАТУС</th><th>HTTP CODE</th><th>RESPONSE TIME</th><th>ОШИБКА</th></tr></thead><tbody>{checks.map((check) => <tr key={check.id}><td>{formatDate(check.checked_at)}</td><td><StatusBadge status={check.status} /></td><td className="mono">{check.http_status_code ?? '—'}</td><td className="mono">{check.response_time_ms == null ? '—' : `${check.response_time_ms} ms`}</td><td className="error-cell">{check.error_message ?? '—'}</td></tr>)}</tbody></table></div>}</section>
  </div>;
}

function ResponseChart({ checks }: { checks: MonitorCheckRead[] }) {
  const values = checks.map((item) => item.response_time_ms ?? 0); const max = Math.max(...values, 1); const min = Math.min(...values, 0);
  const width = 760; const height = 210; const padX = 12; const padY = 18;
  const points = values.map((value, index) => ({ x: padX + (values.length === 1 ? (width - 2 * padX) / 2 : index * (width - 2 * padX) / (values.length - 1)), y: height - padY - (value / max) * (height - 2 * padY) }));
  const line = points.map((point) => `${point.x},${point.y}`).join(' '); const area = `${padX},${height - padY} ${line} ${width - padX},${height - padY}`;
  return <div className="chart-wrap"><div className="chart-scale"><span>{Math.round(max)} ms</span><span>{Math.round(min)} ms</span></div><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="График времени ответа"><defs><linearGradient id="chartFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#7667f5" stopOpacity=".25"/><stop offset="100%" stopColor="#7667f5" stopOpacity="0"/></linearGradient></defs><line x1={padX} y1={height - padY} x2={width - padX} y2={height - padY} stroke="#273047" strokeDasharray="4 5"/><polygon points={area} fill="url(#chartFill)"/><polyline points={line} fill="none" stroke="#8c7cff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"/>{points.map((point, index) => <circle key={checks[index].id} cx={point.x} cy={point.y} r="4" fill={checks[index].status === 'UP' ? '#35c994' : '#f16b79'} stroke="#11182a" strokeWidth="2"><title>{`${values[index]} ms · ${formatDate(checks[index].checked_at)}`}</title></circle>)}</svg><div className="chart-dates"><span>{formatDate(checks[0].checked_at)}</span><span>{formatDate(checks[checks.length - 1].checked_at)}</span></div></div>;
}
