export const hospitalHomeRoute = "/hospital/dashboard";

export function homeRouteForRole(role) {
  if (role === "account") return "/account";
  if (role === "doctor") return "/doctor";
  if (role === "hospital_admin" || role === "branch_admin") return hospitalHomeRoute;
  if (role === "pharmacist") return "/pharmacy/dashboard";
  if (role === "government_authority") return "/government/dashboard";
  if (role === "admin") return "/admin/verification";
  if (role === "lab_tech") return "/lab/dashboard";
  return "/dashboard";
}
