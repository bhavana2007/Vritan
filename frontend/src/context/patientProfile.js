import { createContext, useContext } from 'react';

export const PatientProfileContext = createContext(null);

export function usePatientProfile() {
  const context = useContext(PatientProfileContext);
  if (!context) throw new Error("usePatientProfile must be used within PatientProfileProvider");
  return context;
}
