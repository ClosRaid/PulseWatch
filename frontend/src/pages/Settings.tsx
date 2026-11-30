import { Link } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { PageHeading } from './Dashboard';

export default function Settings() {
  const { user, logout } = useAuth();
  return <div className="page-stack narrow-page"><PageHeading title="Настройки" subtitle="Информация об аккаунте PulseWatch." />
    <section className="panel settings-panel"><div className="panel-heading"><div><h2>Аккаунт</h2><p>Данные текущего пользователя</p></div></div>
      <div className="account-row"><div className="user-avatar large">{user?.email?.[0]?.toUpperCase() ?? 'U'}</div><div><strong>{user?.email}</strong><span>Пользователь PulseWatch</span></div></div>
      <div className="settings-field"><span>Email</span><strong>{user?.email}</strong></div>
      <div className="settings-field"><span>ID пользователя</span><code>{user?.id}</code></div>
      <div className="settings-field"><span>Дата регистрации</span><strong>{user?.created_at ? new Date(user.created_at).toLocaleDateString('ru-RU') : '—'}</strong></div>
      <p className="settings-note">Пароль хранится на сервере в виде хеша и не передаётся в интерфейс. Для проверки учётных данных используйте форму входа.</p>
      <button className="button button-danger" onClick={() => { logout(); window.location.assign('/login'); }}>Выйти из аккаунта</button>
    </section>
    <Link className="back-link" to="/dashboard">← Вернуться к обзору</Link>
  </div>;
}
