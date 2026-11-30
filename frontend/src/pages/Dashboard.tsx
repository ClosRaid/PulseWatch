import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, getApiError } from '../services/api';
import type {
  DashboardRead,
  MonitorCheckRead,
  MonitorChecksPage,
  MonitorRead,
  MonitorStatsRead,
} from '../types/api';
import Loading from '../components/Loading';
import ErrorMessage from '../components/ErrorMessage';
import StatusBadge from '../components/StatusBadge';

interface MonitorRow {
  monitor: MonitorRead;
  stats: MonitorStatsRead | null;
  lastCheck: MonitorCheckRead | null;
}

interface HistoryRow extends MonitorCheckRead {
  monitorName: string;
}

const HISTORY_LIMIT_PER_MONITOR = 100;
const HISTORY_PAGE_SIZES = [10, 25, 50];

export default function Dashboard() {
  const [summary, setSummary] = useState<DashboardRead | null>(null);
  const [rows, setRows] = useState<MonitorRow[]>([]);
  const [history, setHistory] = useState<HistoryRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [historyError, setHistoryError] = useState('');
  const [bulkChecking, setBulkChecking] = useState(false);
  const [bulkResult, setBulkResult] = useState('');
  const [bulkError, setBulkError] = useState('');
  const [checkingMonitorIds, setCheckingMonitorIds] = useState<Set<string>>(() => new Set());
  const [monitorCheckErrors, setMonitorCheckErrors] = useState<Record<string, string>>({});
  const [historyPage, setHistoryPage] = useState(0);
  const [historyPageSize, setHistoryPageSize] = useState(10);
  const [historyOrder, setHistoryOrder] = useState<'desc' | 'asc'>('desc');

  const loadDashboard = useCallback(async () => {
    setError('');
    const [dashboardResult, monitorsResult] = await Promise.allSettled([
      api.get<DashboardRead>('/dashboard'),
      api.get<MonitorRead[]>('/monitors'),
    ]);

    if (dashboardResult.status === 'rejected') {
      throw dashboardResult.reason;
    }
    if (monitorsResult.status === 'rejected') {
      throw monitorsResult.reason;
    }

    setSummary(dashboardResult.value.data);
    const monitorRows = await Promise.all(monitorsResult.value.data.map(async (monitor) => {
      const [statsResult, checksResult] = await Promise.allSettled([
        api.get<MonitorStatsRead>(`/monitors/${monitor.id}/stats`),
        api.get<MonitorChecksPage>(
          `/monitors/${monitor.id}/checks?limit=${HISTORY_LIMIT_PER_MONITOR}&offset=0&order=desc`,
        ),
      ]);

      return {
        monitor,
        stats: statsResult.status === 'fulfilled' ? statsResult.value.data : null,
        checks: checksResult.status === 'fulfilled' ? checksResult.value.data.items : [],
        checksFailed: checksResult.status === 'rejected',
      };
    }));

    setRows(monitorRows.map(({ monitor, stats, checks }) => ({
      monitor,
      stats,
      lastCheck: checks[0] ?? null,
    })));

    const historyRows = monitorRows.flatMap(({ monitor, checks }) =>
      checks.map((check) => ({ ...check, monitorName: monitor.name })),
    );
    historyRows.sort((a, b) => Date.parse(b.checked_at) - Date.parse(a.checked_at));
    setHistory(historyRows);
    setHistoryError(
      monitorRows.some((row) => row.checksFailed)
        ? 'Не удалось получить историю одного или нескольких мониторов. Остальные результаты показаны.'
        : '',
    );
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        await loadDashboard();
      } catch (err) {
        if (active) setError(getApiError(err));
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [loadDashboard]);

  const sortedHistory = useMemo(() => {
    return [...history].sort((a, b) => {
      const difference = Date.parse(a.checked_at) - Date.parse(b.checked_at);
      return historyOrder === 'asc' ? difference : -difference;
    });
  }, [history, historyOrder]);

  const pageCount = Math.max(1, Math.ceil(sortedHistory.length / historyPageSize));
  const visibleHistory = sortedHistory.slice(
    historyPage * historyPageSize,
    (historyPage + 1) * historyPageSize,
  );

  async function runMonitorCheck(monitorId: string) {
    if (checkingMonitorIds.has(monitorId)) return;

    setCheckingMonitorIds((current) => new Set(current).add(monitorId));
    setMonitorCheckErrors((current) => {
      const next = { ...current };
      delete next[monitorId];
      return next;
    });

    try {
      await api.post<MonitorCheckRead>(`/monitors/${monitorId}/check`);
      await loadDashboard();
    } catch (err) {
      setMonitorCheckErrors((current) => ({
        ...current,
        [monitorId]: getApiError(err),
      }));
    } finally {
      setCheckingMonitorIds((current) => {
        const next = new Set(current);
        next.delete(monitorId);
        return next;
      });
    }
  }

  async function runBulkCheck() {
    if (rows.length === 0 || bulkChecking) return;

    setBulkChecking(true);
    setBulkResult('');
    setBulkError('');

    const results = await Promise.allSettled(
      rows.map(({ monitor }) => api.post<MonitorCheckRead>(`/monitors/${monitor.id}/check`)),
    );
    const succeeded = results.filter((result) => result.status === 'fulfilled').length;
    const failed = results.length - succeeded;

    setBulkResult(`Проверка завершена: успешно — ${succeeded}, с ошибкой — ${failed}.`);
    if (failed > 0) {
      const firstFailure = results.find((result) => result.status === 'rejected');
      setBulkError(firstFailure?.status === 'rejected' ? getApiError(firstFailure.reason) : '');
    }

    try {
      await loadDashboard();
    } catch (err) {
      setBulkError(getApiError(err));
    } finally {
      setBulkChecking(false);
    }
  }

  if (loading) return <Loading label="Загружаем состояние мониторинга..." />;
  if (error) return <div className="page-stack"><PageHeading title="Обзор" subtitle="Состояние ваших мониторов." /><ErrorMessage>{error}</ErrorMessage><button className="button button-secondary" onClick={() => window.location.reload()}>Повторить</button></div>;

  return <div className="page-stack">
    <PageHeading title="Обзор" subtitle="Состояние ваших мониторов и результаты последних проверок.">
      <div className="heading-actions">
        <button className="button button-secondary" onClick={runBulkCheck} disabled={bulkChecking || rows.length === 0}>
          {bulkChecking ? 'Проверяем все...' : '↻ Проверить все'}
        </button>
        <Link to="/monitors/new" className="button button-primary">＋ Добавить монитор</Link>
      </div>
    </PageHeading>

    {bulkResult && <div className={`alert ${bulkError ? 'alert-error' : 'alert-success'}`} role="status">
      {bulkResult}{bulkError && <span className="alert-detail"> {bulkError}</span>}
    </div>}

    <section className="stats-grid">
      <Metric label="Всего мониторов" value={summary?.total_monitors ?? 0} icon="▦" detail="В вашем аккаунте" />
      <Metric label="Работают" value={summary?.up_monitors ?? 0} icon="↗" detail="Статус UP" tone="good" />
      <Metric label="Недоступны" value={summary?.down_monitors ?? 0} icon="↘" detail="Статус DOWN" tone="bad" />
      <Metric label="Среднее время ответа" value={summary?.average_response_time_ms == null ? '—' : `${Math.round(summary.average_response_time_ms)} ms`} icon="◷" detail="По успешным проверкам" />
    </section>

    <section className="panel">
      <div className="panel-heading"><div><h2>Ваши мониторы</h2><p>Все отслеживаемые адреса</p></div><span className="count-pill">{rows.length} всего</span></div>
      {rows.length === 0 ? <EmptyState title="Пока нет мониторов" text="Добавьте первый URL, чтобы начать отслеживать его доступность." action={<Link className="button button-primary" to="/monitors/new">Создать монитор →</Link>} /> :
        <div className="table-wrap"><table><thead><tr><th>МОНИТОР</th><th>СТАТУС</th><th>ВРЕМЯ ОТВЕТА</th><th>ИНТЕРВАЛ</th><th>ПОСЛЕДНЯЯ ПРОВЕРКА</th><th>ДЕЙСТВИЕ</th><th /></tr></thead><tbody>
          {rows.map(({ monitor, stats, lastCheck }) => <tr key={monitor.id}>
            <td><Link className="monitor-name" to={`/monitors/${monitor.id}`}>{monitor.name}</Link><span className="table-sub">{monitor.url}</span></td>
            <td><StatusBadge status={stats?.current_status ?? 'UNKNOWN'} /></td>
            <td className="mono">{stats?.average_response_time_ms == null ? '—' : `${Math.round(stats.average_response_time_ms)} ms`}</td>
            <td>{monitor.interval_seconds}s</td>
            <td>{lastCheck ? formatDate(lastCheck.checked_at) : 'Нет проверок'}</td>
            <td>
              <button
                className="button button-secondary monitor-check-button"
                onClick={() => runMonitorCheck(monitor.id)}
                disabled={checkingMonitorIds.has(monitor.id)}
                title="Запустить немедленную проверку этого монитора"
              >
                {checkingMonitorIds.has(monitor.id) ? 'Проверяем...' : '↻ Проверить сейчас'}
              </button>
              {monitorCheckErrors[monitor.id] && <span className="table-action-error" role="alert">{monitorCheckErrors[monitor.id]}</span>}
            </td>
            <td><Link className="row-arrow" to={`/monitors/${monitor.id}`}>→</Link></td>
          </tr>)}
        </tbody></table></div>}
    </section>

    <section className="panel">
      <div className="panel-heading history-heading">
        <div><h2>История проверок всех мониторов</h2><p>Объединённая история по вашим мониторам</p></div>
        <div className="history-controls">
          <label>Сортировка
            <select value={historyOrder} onChange={(event) => { setHistoryOrder(event.target.value as 'asc' | 'desc'); setHistoryPage(0); }}>
              <option value="desc">Сначала новые</option>
              <option value="asc">Сначала старые</option>
            </select>
          </label>
          <label>На странице
            <select value={historyPageSize} onChange={(event) => { setHistoryPageSize(Number(event.target.value)); setHistoryPage(0); }}>
              {HISTORY_PAGE_SIZES.map((size) => <option key={size} value={size}>{size}</option>)}
            </select>
          </label>
        </div>
      </div>
      {historyError && <div className="history-warning">{historyError}</div>}
      {history.length === 0 ? <div className="empty-inline">История проверок пока пуста.</div> : <>
        <div className="checks-list">{visibleHistory.map((check) => <div className="check-row" key={check.id}>
          <span className={`check-symbol ${check.status === 'UP' ? 'check-good' : 'check-bad'}`}>{check.status === 'UP' ? '✓' : '!'}</span>
          <div className="check-main"><Link to={`/monitors/${check.monitor_id}`}>{check.monitorName}</Link><span>{formatDate(check.checked_at)}</span></div>
          <StatusBadge status={check.status} />
          <span className="mono check-time">{check.response_time_ms == null ? '—' : `${check.response_time_ms} ms`}</span>
        </div>)}</div>
        <div className="history-pagination">
          <span>Показано {historyPage * historyPageSize + 1}–{Math.min((historyPage + 1) * historyPageSize, sortedHistory.length)} из {sortedHistory.length}</span>
          <div>
            <button className="button button-secondary" onClick={() => setHistoryPage((page) => Math.max(0, page - 1))} disabled={historyPage === 0}>Назад</button>
            <span>Страница {historyPage + 1} из {pageCount}</span>
            <button className="button button-secondary" onClick={() => setHistoryPage((page) => Math.min(pageCount - 1, page + 1))} disabled={historyPage >= pageCount - 1}>Далее</button>
          </div>
        </div>
      </>}
      <div className="history-footnote">Загружается до {HISTORY_LIMIT_PER_MONITOR} последних проверок для каждого монитора.</div>
    </section>
  </div>;
}

export function PageHeading({ title, subtitle, children }: { title: string; subtitle: string; children?: ReactNode }) {
  return <div className="page-heading"><div><div className="eyebrow">PULSEWATCH / WORKSPACE</div><h1>{title}</h1><p>{subtitle}</p></div>{children}</div>;
}
export function Metric({ label, value, icon, detail, tone }: { label: string; value: string | number; icon: string; detail: string; tone?: 'good' | 'bad' }) {
  return <div className="metric-card"><div className="metric-top"><span>{label}</span><span className={`metric-icon ${tone ?? ''}`}>{icon}</span></div><strong>{value}</strong><small>{detail}</small></div>;
}
export function EmptyState({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return <div className="empty-state"><span className="empty-icon">⌁</span><h3>{title}</h3><p>{text}</p>{action}</div>;
}
export function formatDate(value: string) { return new Date(value).toLocaleString('ru-RU', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }); }
