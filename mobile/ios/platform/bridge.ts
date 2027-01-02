import "./ios.css";
import { capabilities as base } from "./native";
export { isolateDemo, native } from "./native";
export const capabilities = { ...base, personal: import.meta.env.VITE_MONORI_PERSONAL === "1" };
