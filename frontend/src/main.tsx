import "@fontsource/atkinson-hyperlegible-next/400.css";
import "@fontsource/atkinson-hyperlegible-next/600.css";
import "@fontsource/atkinson-hyperlegible-next/700.css";
import "@fontsource/atkinson-hyperlegible-mono/400.css";
import { StrictMode, lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { startLive } from "./lib/store";
import Ops from "./ops/Ops";
import "./styles.css";

const Mobile = lazy(() => import("./mobile/Mobile"));
const isMobile = location.pathname.replace(/\/+$/, "") === "/m";

startLive();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {isMobile ? <Suspense fallback={null}><Mobile /></Suspense> : <Ops />}
  </StrictMode>,
);
