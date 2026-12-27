import { Boxes, CodeXml, Database, FlaskConical, GitMerge } from "lucide-react";

export function Brand() {
  return (
    <div className="brand">
      <img src="/mark.svg" alt="" />
      AgentStudio
    </div>
  );
}

export function Blueprint() {
  const tiles = [
    { x: 112, y: 171, Icon: CodeXml },
    { x: 390, y: 95, Icon: Database },
    { x: 483, y: 277, Icon: FlaskConical },
    { x: 196, y: 356, Icon: GitMerge },
  ];
  return (
    <svg className="art" viewBox="0 0 600 460" fill="none" aria-hidden="true">
      <defs>
        <pattern id="grid" width="64" height="36" patternUnits="userSpaceOnUse">
          <path
            d="M0 0 64 36M64 0 0 36"
            stroke="#9fafff"
            opacity=".18"
            strokeWidth=".7"
          />
          <circle cx="32" cy="18" r="1.6" fill="#939fff" opacity=".6" />
        </pattern>
        <radialGradient id="fade">
          <stop offset=".42" stopColor="white" />
          <stop offset="1" stopColor="black" />
        </radialGradient>
        <mask id="vignette">
          <ellipse cx="300" cy="235" rx="330" ry="220" fill="url(#fade)" />
        </mask>
        <linearGradient id="chip" x2=".85" y2=".75">
          <stop stopColor="#9eb5ff" />
          <stop offset="1" stopColor="#4d54e4" />
        </linearGradient>
        <linearGradient id="edge">
          <stop stopColor="#575ee1" />
          <stop offset=".5" stopColor="#879bfe" />
          <stop offset=".51" stopColor="#3f44ac" />
          <stop offset="1" stopColor="#222b90" />
        </linearGradient>
        <path
          id="wire"
          d="M112 180v22l78 44 71-40M390 109v25l-70 40v36M483 290l-54 31-99-56M196 370l93-52v-49"
        />
      </defs>
      <rect width="600" height="460" fill="url(#grid)" mask="url(#vignette)" />
      <use href="#wire" stroke="#6170d8" strokeWidth="5" opacity=".6" />
      <use
        href="#wire"
        stroke="#a4ffe9"
        strokeWidth="2"
        strokeDasharray="7 5"
      />
      <g stroke="#8091ff" strokeWidth="1.2" opacity=".6" strokeDasharray="4 5">
        <path d="m112 171 278-156 160 90-95 54M483 275l80-45-112-63M194 356 31 264l98-55" />
      </g>
      {tiles.map(({ x, y, Icon }) => (
        <g transform={"translate(" + x + " " + y + ")"} key={x}>
          <path d="m-42 0v10l42 24 42-24V0" fill="#273475" stroke="#657de7" />
          <path d="M-42 0 0-24 42 0 0 24Z" fill="#35468b" stroke="#a9b8ff" />
          <Icon x={-14} y={-19} size={28} stroke="#f2f5ff" strokeWidth={1.6} />
        </g>
      ))}
      {[42, 21, 0].map((offset) => (
        <g key={offset} transform={"translate(300 " + (196 + offset) + ")"}>
          <path
            d="m-89 0v13l89 51 89-51V0"
            fill="url(#edge)"
            stroke="#8794ff"
          />
          <path
            d="M-89 0 0-51 89 0 0 51Z"
            fill={offset ? "#3644b1" : "url(#chip)"}
            stroke="#bfcaff"
            strokeWidth="1.4"
          />
          <path
            d="m-68 19 22 13"
            stroke="#a4ffe9"
            strokeWidth="3"
            strokeLinecap="round"
            strokeDasharray="1 6"
          />
        </g>
      ))}
      <Boxes x="271" y="164" size={58} stroke="white" strokeWidth={1.4} />
    </svg>
  );
}
