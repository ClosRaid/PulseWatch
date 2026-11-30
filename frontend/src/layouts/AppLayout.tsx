import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

export default function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const handleLogout = () => { logout(); navigate('/login'); };

  return <div className="app-shell">
    <aside className="sidebar">
      <NavLink to="/dashboard" className="brand"><span className="brand-mark">P</span><span>Pulse<span>Watch</span></span></NavLink>
      <div className="nav-caption">WORKSPACE</div>
      <nav className="main-nav">
        <NavLink to="/dashboard"> <span className="nav-icon">▦</span> Обзор</NavLink>
        <NavLink to="/monitors/new"><span className="nav-icon">＋</span> Добавить монитор</NavLink>
        <NavLink to="/settings"><span className="nav-icon">⚙</span> Настройки</NavLink>
      </nav>
      <div className="sidebar-bottom"><div className="user-avatar">{user?.email?.[0]?.toUpperCase() ?? 'U'}</div><div className="user-meta"><strong>{user?.email}</strong><span>Личный аккаунт</span></div><button className="icon-button" onClick={handleLogout} title="Выйти" aria-label="Выйти">↗</button></div>
    </aside>
    <main className="main-area"><header className="topbar"><div><span className="topbar-label">MONITORING /</span> <span>Workspace</span></div><div className="topbar-right"><span className="live-dot" /> Все системы работают</div></header><div className="page-content"><Outlet /></div></main>
  </div>;
}
