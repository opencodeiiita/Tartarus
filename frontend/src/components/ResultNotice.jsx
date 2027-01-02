export default function ResultNotice({
  icon,
  iconClassName = 'text-crimson',
  title,
  children,
  actions,
  role,
}) {
  const Icon = icon;

  return (
    <div role={role} className="result-notice">
      <Icon className={`mt-0.5 h-5 w-5 shrink-0 ${iconClassName}`} aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-3">
        <h2>{title}</h2>
        <div className="text-sm text-ink-muted">{children}</div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  );
}
