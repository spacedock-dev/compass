import { HELP_DOCS, docUrl, useReleaseVersion } from './docUrl';

/* One card's closing row of links, pinned to the running version. */
export function HelpDocLinks({
  label,
  docs,
}: {
  readonly label: string;
  readonly docs: readonly (typeof HELP_DOCS)[keyof typeof HELP_DOCS][];
}) {
  const version = useReleaseVersion();
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-wrap gap-x-6 gap-y-2 p-6 pt-4">
      {docs.map(({ label: text, path }) => (
        <li key={path}>
          <a
            href={docUrl(path, version)}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary underline underline-offset-[3px]"
          >
            {text}
          </a>
        </li>
      ))}
    </ul>
  );
}
