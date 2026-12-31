import type { CopilotKind } from "./copilotApi";

type IconName = CopilotKind | "copilot" | "close" | "new" | "earlier" | "send";

/** Each drawn in lines on a square of 24. */
const paths: Record<IconName, string> = {
  claims: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  customers: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.500-6 8-6s8 2 8 6",
  context:
    "M12 6c-2-1.500-5-2-8-2v14c3 0 6 .5 8 2 2-1.500 5-2 8-2V4c-3 0-6 .5-8 2zM12 6v14",
  work: "M3 13h4l3-8 4 14 3-6h4",
  memory: "M6 3h12v18l-6-5-6 5z",
  action: "M13 2 4 14h7l-1 8 9-12h-7z",
  copilot:
    "M12 3l1.800 5.200L19 10l-5.200 1.800L12 17l-1.800-5.200L5 10l5.200-1.800zM19 15l.8 2.200L22 18l-2.200.8L19 21l-.8-2.200L16 18l2.200-.8z",
  close: "M9 5l7 7-7 7",
  new: "M12 5v14M5 12h14",
  earlier: "M12 21a9 9 0 1 0-9-9M3 6v6h6M12 7v5l3 2",
  send: "M12 20V5M5 12l7-7 7 7",
};

export function Icon({ name }: Readonly<{ name: IconName }>) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}
