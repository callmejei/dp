import { createContext, useContext } from "react";

export const SessionContext = createContext(null);
export const useSession = () => useContext(SessionContext);

// What the current module's own backend says about the user: { username, roles, permissions }.
export const ModuleContext = createContext(null);
export const useModuleUser = () => useContext(ModuleContext);
