/** The launcher's closed state: a crown crust pizza (a ring of stuffed crust pockets) seen from above. */

const C = 32; // centre of the 64×64 viewBox
const at = (r: number, deg: number) => {
  const a = (deg * Math.PI) / 180;
  return { x: C + r * Math.cos(a), y: C + r * Math.sin(a) };
};

const POCKETS = Array.from({ length: 12 }, (_, i) => i * 30);
const PEPPERONI = [
  { r: 0, d: 0 },
  { r: 11, d: 20 },
  { r: 11, d: 110 },
  { r: 11, d: 200 },
  { r: 11, d: 290 },
];
const OLIVES = [65, 155, 245, 335].map((d) => at(15, d));
const CAPSICUM = [40, 130, 220, 310].map((d) => ({ ...at(6.5, d), d }));

export default function PizzaIcon({ size = 64 }: { size?: number }) {
  return (
    <svg viewBox="0 0 64 64" width={size} height={size} aria-hidden>
      {/* crown crust: base ring plus twelve stuffed pockets */}
      <circle cx={C} cy={C} r={26} fill="#d48a2a" />
      {POCKETS.map((d) => {
        const p = at(25.5, d);
        const h = at(26.5, d - 8);
        return (
          <g key={d}>
            <circle cx={p.x} cy={p.y} r={6} fill="#e3a447" stroke="#a9651b" strokeWidth={0.9} />
            <ellipse cx={h.x} cy={h.y} rx={2.2} ry={1.3} fill="#f7d58c" transform={`rotate(${d} ${h.x} ${h.y})`} />
          </g>
        );
      })}

      {/* sauce edge and cheese */}
      <circle cx={C} cy={C} r={20.5} fill="#c4362b" />
      <circle cx={C} cy={C} r={19.3} fill="#ffcf4d" />
      <circle cx={24} cy={40} r={4} fill="#ffe08a" />
      <circle cx={41} cy={24} r={3.2} fill="#ffe08a" />
      <circle cx={38} cy={42} r={2.4} fill="#ffe08a" />

      {/* slice cuts */}
      {[0, 45, 90, 135].map((d) => {
        const a = at(19.3, d);
        const b = at(19.3, d + 180);
        return <line key={d} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#b9822a" strokeOpacity={0.45} strokeWidth={0.8} />;
      })}

      {/* toppings */}
      {PEPPERONI.map(({ r, d }) => {
        const p = at(r, d);
        return (
          <g key={`${r}-${d}`}>
            <circle cx={p.x} cy={p.y} r={3.6} fill="#b8261c" />
            <circle cx={p.x - 1.1} cy={p.y - 0.8} r={0.7} fill="#8a1a13" />
            <circle cx={p.x + 1.2} cy={p.y + 0.9} r={0.6} fill="#8a1a13" />
          </g>
        );
      })}
      {OLIVES.map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r={1.6} fill="none" stroke="#2b2b2b" strokeWidth={1.1} />
      ))}
      {CAPSICUM.map((p) => (
        <path
          key={p.d}
          d={`M${p.x - 2} ${p.y} q2 -2.2 4 0`}
          fill="none"
          stroke="#3f9b3a"
          strokeWidth={1.3}
          strokeLinecap="round"
          transform={`rotate(${p.d} ${p.x} ${p.y})`}
        />
      ))}
    </svg>
  );
}
