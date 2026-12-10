"""Geography and sizing for the isolated synthetic healthcare dataset."""

from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True)
class City:
    name: str
    district: str
    state: str
    language: str


CITIES = (
    City("Bhimavaram", "West Godavari", "Andhra Pradesh", "Telugu"),
    City("Vijayawada", "NTR", "Andhra Pradesh", "Telugu"),
    City("Hyderabad", "Hyderabad", "Telangana", "Telugu"),
    City("Bengaluru", "Bengaluru Urban", "Karnataka", "Kannada"),
    City("Mumbai", "Mumbai", "Maharashtra", "Marathi"),
    City("Visakhapatnam", "Visakhapatnam", "Andhra Pradesh", "Telugu"),
    City("Tirupati", "Tirupati", "Andhra Pradesh", "Telugu"),
    City("Warangal", "Warangal", "Telangana", "Telugu"),
    City("Chennai", "Chennai", "Tamil Nadu", "Tamil"),
    City("Kochi", "Ernakulam", "Kerala", "Malayalam"),
    City("Pune", "Pune", "Maharashtra", "Marathi"),
    City("New Delhi", "New Delhi", "Delhi", "Hindi"),
    City("Kolkata", "Kolkata", "West Bengal", "Bengali"),
    City("Ahmedabad", "Ahmedabad", "Gujarat", "Gujarati"),
    City("Bhubaneswar", "Khordha", "Odisha", "Odia"),
)


@dataclass(frozen=True)
class Profile:
    cities: int
    patients: int
    hospitals: int
    branches: int
    doctors: int
    pharmacies: int
    laboratories: int
    family_members: int
    medical_records: int
    appointments: int
    prescriptions: int
    diagnostic_orders: int
    laboratory_reports: int
    pharmacy_transactions: int
    consent_requests: int
    available_slots: int
    notifications: int

    def distribution(self):
        totals = asdict(self)
        del totals["cities"]
        return [
            {name: total // self.cities + int(index < total % self.cities) for name, total in totals.items()}
            for index in range(self.cities)
        ]


SMALL = Profile(5, 100, 10, 15, 30, 10, 10, 30, 200, 150, 65, 50, 35, 50, 135, 500, 165)
DEMO = Profile(15, 1500, 45, 75, 300, 90, 60, 500, 6000, 4500, 2000, 1500, 1000, 1500, 2000, 15000, 5000)


def get_profile(name: str, stress_multiplier: int) -> Profile:
    if name != "stress" and stress_multiplier != 1:
        raise ValueError("The stress multiplier applies only to the stress profile")
    if name == "small":
        return SMALL
    if name == "demo":
        return DEMO
    if not 2 <= stress_multiplier <= 10:
        raise ValueError("Choose a stress multiplier between 2 and 10")
    return replace(DEMO, **{
        key: value * stress_multiplier for key, value in asdict(DEMO).items() if key != "cities"
    })
