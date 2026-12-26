import "./progressRing.css";

const SIZE = 14;
const STROKE = 2.5;
const R = (SIZE - STROKE) / 2;
const CIRCUMFERENCE = 2 * Math.PI * R;

export default function ProgressRing({ value, label }: { value: number; label: string }) {
    const fraction = Math.max(0, Math.min(1, value));
    return (
        <span className="progress-ring" role="status" aria-label={label} title={label}>
            <svg
                className="progress-ring__svg"
                width={SIZE}
                height={SIZE}
                viewBox={`0 0 ${SIZE} ${SIZE}`}
                aria-hidden="true"
            >
                <circle
                    className="progress-ring__track"
                    cx={SIZE / 2}
                    cy={SIZE / 2}
                    r={R}
                    fill="none"
                    strokeWidth={STROKE}
                />
                <circle
                    className="progress-ring__value"
                    cx={SIZE / 2}
                    cy={SIZE / 2}
                    r={R}
                    fill="none"
                    strokeWidth={STROKE}
                    strokeLinecap="round"
                    strokeDasharray={CIRCUMFERENCE}
                    strokeDashoffset={CIRCUMFERENCE * (1 - fraction)}
                />
            </svg>
        </span>
    );
}
