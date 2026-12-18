import { createContext, useContext } from 'react';

export const PrescriptionContext = createContext(null);

export function usePrescriptions() {
  const context = useContext(PrescriptionContext);
  if (!context) throw new Error("usePrescriptions must be used within PrescriptionProvider");
  return context;
}
