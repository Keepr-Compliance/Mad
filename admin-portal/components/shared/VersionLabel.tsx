/**
 * BACKLOG-4307: release version and short commit, small, in the bottom right
 * corner of a sign-in page. The parent must be `relative` with room in its
 * bottom padding, so the label stays below the content when the page scrolls.
 */
export function VersionLabel() {
  const version = process.env.NEXT_PUBLIC_APP_VERSION;
  const commit = process.env.NEXT_PUBLIC_APP_COMMIT;
  if (!version) return null;
  return (
    <p
      data-testid="version-label"
      className="absolute text-[11px] leading-none"
      style={{
        color: '#868B9A',
        right: 'max(0.5rem, env(safe-area-inset-right))',
        bottom: 'max(0.5rem, env(safe-area-inset-bottom))',
      }}
    >
      <span className="sr-only">Version </span>
      {commit ? `${version} · ${commit}` : version}
    </p>
  );
}
