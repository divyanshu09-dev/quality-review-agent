import { useEffect, useState } from "react";
import {
  ensureAuthenticated,
  getState,
  hostKind,
  refresh,
  signIn,
  subscribe,
  trySignInPopup,
} from "./qrAuth";

/** Subscribes the component tree to the SSO state machine in qrAuth. */
export default function useQrAuth() {
  const [auth, setAuth] = useState(getState());

  useEffect(() => {
    const unsubscribe = subscribe(setAuth);
    return unsubscribe;
  }, []);

  return {
    ...auth,
    authenticated: auth.status === "authenticated",
    signIn,
    refresh,
    ensureAuthenticated,
    trySignInPopup,
    isWordOnline: hostKind() === "online",
  };
}
