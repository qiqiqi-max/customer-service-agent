import { useId } from "react";

export function ScenarioArt({ id }: { id: string }) {
  const gradient = useId();
  return (
    <svg className="scenario-art" viewBox="0 0 96 96" aria-hidden="true" fill={`url(#${gradient})`}>
      <defs>
        <linearGradient id={gradient} x1="0" y1="0" x2="0.65" y2="1">
          <stop stopColor="var(--light)" />
          <stop offset="1" stopColor="var(--deep)" />
        </linearGradient>
      </defs>
      {id === "sales" && <>
        <path d="M18 31Q18 26 24 26H72Q78 26 78 31L83 75Q84 84 74 84H22Q12 84 13 75Z" />
        <path d="M34 35V24a14 14 0 0 1 28 0v11" fill="none" stroke="var(--deep)" strokeWidth="5" strokeLinecap="round" />
        <path d="m47 39 5 12 12 5-12 5-5 12-5-12-12-5 12-5Z" fill="white" />
      </>}
      {id === "order" && <g stroke="white" strokeWidth="2" strokeLinejoin="round">
        <path d="M9 28 48 9l39 19v41L48 88 9 69Z" />
        <path d="M9 28 48 47 87 28 48 9Z" fill="white" fillOpacity=".2" />
        <path d="M48 47v41" />
        <path d="m25 20 39 19v15l8-4V35L33 16Z" fill="white" fillOpacity=".74" stroke="none" />
      </g>}
      {id === "logistics" && <>
        <path d="M5 28q0-7 7-7h40q7 0 7 7v40H5Z" />
        <path d="M62 35h14l15 18v15H62Z" />
        <path d="M67 40h7l10 12H67Z" fill="white" />
        <path d="M15 39h25M15 48h16" stroke="white" strokeWidth="4" strokeLinecap="round" />
        <g stroke="white" strokeWidth="3" fill="var(--deep)"><circle cx="23" cy="69" r="10" /><circle cx="73" cy="69" r="10" /></g>
      </>}
      {id === "refund" && <>
        <circle cx="49" cy="48" r="37" />
        <path d="m38 31-12 12 12 12M27 43h29a12 12 0 1 1 0 24H44" fill="none" stroke="white" strokeWidth="6" strokeLinecap="round" strokeLinejoin="round" />
      </>}
    </svg>
  );
}
