export default function ErrorMessage({ children }: { children: string }) {
  return <div className="alert alert-error" role="alert">{children}</div>;
}
