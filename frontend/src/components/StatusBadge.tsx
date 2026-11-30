export default function StatusBadge({ status }: { status: 'UP' | 'DOWN' | 'UNKNOWN' }) {
  return <span className={`status status-${status.toLowerCase()}`}><i />{status}</span>;
}
