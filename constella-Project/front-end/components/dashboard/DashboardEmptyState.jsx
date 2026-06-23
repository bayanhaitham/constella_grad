export default function DashboardEmptyState({ title, children }) {
  return (
    <div className="co-empty">
      <strong>{title}</strong>
      {children ? <p>{children}</p> : null}
    </div>
  );
}
