import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { CustomerPortal } from "./views/CustomerPortal";
import "./styles/index.css";

const isCustomerPortal = /^\/customer\/?$/.test(window.location.pathname);
if (isCustomerPortal) document.title = "在线客服";

createRoot(document.getElementById("root") as HTMLElement).render(
  <StrictMode>
    {isCustomerPortal ? <CustomerPortal /> : <App />}
  </StrictMode>
);
