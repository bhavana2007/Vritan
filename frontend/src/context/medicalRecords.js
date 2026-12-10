import { createContext, useContext } from "react";

export const MedicalRecordContext = createContext(null);

export function useMedicalRecords() {
  const context = useContext(MedicalRecordContext);
  if (!context) throw new Error("useMedicalRecords must be used within MedicalRecordProvider");
  return context;
}
