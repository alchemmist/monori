export const formatYandexCode = (value: string, length: number) => {
    const digits = value.replace(/\D/g, "").slice(0, length);
    return length === 6 && digits.length > 3 ? `${digits.slice(0, 3)}-${digits.slice(3)}` : digits;
};

export const formatCountdown = (seconds: number) =>
    `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
