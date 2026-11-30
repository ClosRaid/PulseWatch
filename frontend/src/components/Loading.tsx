export default function Loading({ label = 'Загрузка...' }: { label?: string }) {
  return <div className="loading"><span className="spinner" />{label}</div>;
}
