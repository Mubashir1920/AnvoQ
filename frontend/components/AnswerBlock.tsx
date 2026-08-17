import ReactMarkdown, { type Components } from "react-markdown";

// Citation markers ("[1]", "[12]") come back as plain bracketed numbers in
// the model's output — rewritten into real markdown links here so remark
// renders them as `<a>` elements the components map below can style as
// citation-marker, same look the plain-text version used.
function withCitationLinks(text: string): string {
  return text.replace(/\[(\d+)\]/g, "[[$1]](#citation-$1)");
}

const components: Components = {
  a: ({ href, children }) => (
    <a href={href} className="citation-marker">
      {children}
    </a>
  ),
  p: ({ children }) => <p className="mb-3 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="mb-3 list-disc space-y-1 pl-5 last:mb-0">{children}</ul>,
  ol: ({ children }) => <ol className="mb-3 list-decimal space-y-1 pl-5 last:mb-0">{children}</ol>,
  li: ({ children }) => <li className="pl-1">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold text-text">{children}</strong>,
  h1: ({ children }) => <h3 className="mb-2 font-display text-base">{children}</h3>,
  h2: ({ children }) => <h3 className="mb-2 font-display text-base">{children}</h3>,
  h3: ({ children }) => <h3 className="mb-2 font-display text-base">{children}</h3>,
  code: ({ children }) => (
    <code className="rounded-sm bg-paper-dim px-1 py-0.5 font-mono text-[0.85em]">{children}</code>
  ),
};

export function AnswerBlock({ text, streaming }: { text: string; streaming?: boolean }) {
  return (
    <div className="font-sans leading-relaxed text-text">
      <ReactMarkdown components={components}>{withCitationLinks(text)}</ReactMarkdown>
      {streaming && (
        <span className="streaming-caret ml-0.5 inline-block h-4 w-2 translate-y-0.5 bg-wine align-middle" />
      )}
    </div>
  );
}
