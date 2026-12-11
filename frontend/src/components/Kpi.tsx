import type { ReactNode } from "react";
import { Link } from "react-router-dom";

/** A figure of a home page (the cabinet's, the admin's overview): its label, the value and a
 * note under it; with `to`, the whole tile is a link. */
export function Kpi({
  to,
  label,
  value,
  note,
}: {
  to?: string;
  label: string;
  value: ReactNode;
  note?: ReactNode;
}) {
  const body = (
    <>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {note && <span className="kpi-note">{note}</span>}
    </>
  );
  return to ? (
    <Link className="kpi" to={to}>
      {body}
    </Link>
  ) : (
    <div className="kpi">{body}</div>
  );
}
