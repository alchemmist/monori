import { useNewYearPreference } from "../useNewYearPreference.js";
import { useEffect, useState } from "react";
import "./NewYear.css";

function inSeason() {
    const now = new Date();
    const month = now.getMonth();
    return (month === 11 && now.getDate() >= 20) || (month === 0 && now.getDate() <= 10);
}

const arms = [
    "M0 0V-8 M-2.2 -6.8L0 -4.5L2.2 -6.8",
    "M0 0V-8 M-2 -7L0 -5L2 -7 M-2 -4.5L0 -2.7L2 -4.5",
    "M0 0V-8 M-1.6 -3L0 -5L1.6 -3 M-1.5 -7L0 -5.5L1.5 -7",
];

export function NewYear() {
    const [enabled] = useNewYearPreference();
    const [season, setSeason] = useState(inSeason);
    useEffect(() => {
        let timer: number;
        function refresh() {
            setSeason(inSeason());
            window.clearTimeout(timer);
            timer = window.setTimeout(refresh, new Date().setHours(24, 0, 0, 0) - Date.now());
        }
        refresh();
        document.addEventListener("visibilitychange", refresh);
        return () => {
            window.clearTimeout(timer);
            document.removeEventListener("visibilitychange", refresh);
        };
    }, []);
    if (!enabled || !season) return null;
    return (
        <div className="winter-snow" aria-hidden="true">
            {Array.from({ length: 55 }, (_, i) => {
                const duration = 18 + ((i * 7) % 23);
                const crystal = i % 5 < 2;
                const size = crystal ? 12 + (i % 7) : 2 + (i % 3);
                return (
                    <span
                        key={i}
                        style={{
                            left: `${(i * 61.803) % 100}%`,
                            animationDelay: `-${(i * 13.47) % duration}s`,
                            width: size,
                            height: size,
                            animationDuration: `${duration}s`,
                        }}
                    >
                        {crystal && (
                            <svg
                                viewBox="-9 -9 18 18"
                                fill="none"
                                stroke="currentColor"
                                strokeWidth="1.15"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                            >
                                {[0, 60, 120, 180, 240, 300].map((angle) => (
                                    <path
                                        key={angle}
                                        d={arms[i % 3]}
                                        transform={`rotate(${angle})`}
                                    />
                                ))}
                            </svg>
                        )}
                    </span>
                );
            })}
        </div>
    );
}
