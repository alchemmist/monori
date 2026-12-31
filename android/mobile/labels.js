import ru from "./ru.json";
const russian = navigator.language.startsWith("ru");
document.documentElement.lang = russian ? "ru" : "en";
export const t = (label) => (russian ? (ru[label] ?? label) : label);
