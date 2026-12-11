/** A thin bar in a table cell: its length shows the size, the number stays in the cell
 * («Аналитика», the admin's «Поступления по месяцам»). */
export function Bar({
  value,
  max,
  tone = "a",
  label,
}: {
  value: number;
  max: number;
  tone?: string;
  label: string;
}) {
  const width = max > 0 && value > 0 ? Math.max((value / max) * 100, 2) : 0;
  return (
    <span className="bar" title={label} aria-hidden="true">
      <span className={`bar-fill tone-${tone}`} style={{ width: `${width}%` }} />
    </span>
  );
}
