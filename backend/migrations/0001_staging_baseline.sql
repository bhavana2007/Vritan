CREATE TABLE IF NOT EXISTS admins (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	email VARCHAR(100) NOT NULL, 
	password VARCHAR(255) NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	is_active BOOL NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS laboratories (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	vritan_id VARCHAR(50), 
	name VARCHAR(255) NOT NULL, 
	license_number VARCHAR(100) NOT NULL, 
	address VARCHAR(255), 
	is_active BOOL, 
	verification_status VARCHAR(50) NOT NULL, 
	verification_document_url VARCHAR(255), 
	created_at DATETIME DEFAULT now(), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medicines_master (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(255) NOT NULL, 
	generic_name VARCHAR(255), 
	brand_name VARCHAR(255), 
	aliases TEXT, 
	dosage_form VARCHAR(100), 
	strength VARCHAR(100), 
	unit VARCHAR(50), 
	route VARCHAR(100), 
	manufacturer VARCHAR(255), 
	source VARCHAR(50), 
	source_id VARCHAR(100), 
	default_strength VARCHAR(100), 
	default_unit VARCHAR(50), 
	default_route VARCHAR(100), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS users (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	`role` VARCHAR(50), 
	password VARCHAR(255), 
	phone_number VARCHAR(20), 
	firebase_uid VARCHAR(128), 
	email VARCHAR(255), 
	vritan_id VARCHAR(50), 
	verification_status VARCHAR(50), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS doctors (
	user_id INTEGER NOT NULL, 
	vritan_id VARCHAR(50), 
	full_name VARCHAR(100), 
	email VARCHAR(100), 
	phone VARCHAR(20), 
	hospital VARCHAR(100), 
	hospital_vritan_id VARCHAR(50), 
	unregistered_hospital_name VARCHAR(255), 
	unregistered_hospital_address TEXT, 
	hospital_registered BOOL NOT NULL, 
	practice_type VARCHAR(100), 
	clinic_name VARCHAR(255), 
	qualification VARCHAR(255), 
	registration_council VARCHAR(255), 
	specialization VARCHAR(100), 
	secondary_specialization VARCHAR(100), 
	languages_spoken TEXT, 
	clinic_address TEXT, 
	clinic_pin_code VARCHAR(20), 
	clinic_state VARCHAR(100), 
	clinic_district VARCHAR(100), 
	clinic_mandal VARCHAR(100), 
	clinic_city VARCHAR(100), 
	consultation_modes VARCHAR(100), 
	medical_license_number VARCHAR(100), 
	years_of_experience INTEGER, 
	profile_image_url VARCHAR(255), 
	verification_document_url VARCHAR(255), 
	identity_proof_url VARCHAR(255), 
	degree_certificates_url VARCHAR(255), 
	signature_image_url VARCHAR(255), 
	is_verified BOOL NOT NULL, 
	verification_status VARCHAR(50) NOT NULL, 
	email_notifications BOOL NOT NULL, 
	prescription_alerts BOOL NOT NULL, 
	profile_visibility VARCHAR(50) NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	PRIMARY KEY (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS email_verification_tokens (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	token VARCHAR(128) NOT NULL, 
	user_id INTEGER NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	is_used BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	attempt_count INTEGER NOT NULL, 
	token_type VARCHAR(50) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS government_authorities (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	authority_uid VARCHAR(50), 
	vritan_id VARCHAR(50), 
	agency_name VARCHAR(255) NOT NULL, 
	authority_level VARCHAR(50), 
	country VARCHAR(100), 
	jurisdiction_level VARCHAR(50), 
	jurisdiction_region VARCHAR(100), 
	state VARCHAR(100), 
	district VARCHAR(100), 
	office_address TEXT, 
	official_email VARCHAR(255) NOT NULL, 
	official_phone VARCHAR(50), 
	department_head VARCHAR(255), 
	authorized_officer_name VARCHAR(255) NOT NULL, 
	officer_name VARCHAR(255), 
	designation VARCHAR(255) NOT NULL, 
	gov_employee_id VARCHAR(100), 
	gov_id_card_url VARCHAR(255), 
	gov_authorization_letter_url VARCHAR(255), 
	digital_signature_cert_url VARCHAR(255), 
	is_active BOOL, 
	is_verified BOOL, 
	verification_status VARCHAR(50) NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	PRIMARY KEY (id), 
	UNIQUE (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lab_technicians (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	laboratory_id INTEGER NOT NULL, 
	full_name VARCHAR(255) NOT NULL, 
	employee_id VARCHAR(100) NOT NULL, 
	email VARCHAR(100) NOT NULL, 
	phone VARCHAR(20), 
	profile_image_url VARCHAR(255), 
	is_active BOOL, 
	created_at DATETIME DEFAULT now(), 
	PRIMARY KEY (id), 
	UNIQUE (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(laboratory_id) REFERENCES laboratories (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notification_preferences (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	alerts_appointment BOOL, 
	alerts_pharmacy BOOL, 
	alerts_laboratory BOOL, 
	alerts_ai BOOL, 
	alerts_admin BOOL, 
	channel_in_app BOOL, 
	channel_email BOOL, 
	channel_sms BOOL, 
	quiet_hours_start VARCHAR(5), 
	quiet_hours_end VARCHAR(5), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	notification_uid VARCHAR(36), 
	recipient_user_id INTEGER, 
	user_id INTEGER NOT NULL, 
	recipient_role VARCHAR(50), 
	title VARCHAR(255) NOT NULL, 
	message TEXT NOT NULL, 
	priority VARCHAR(50) NOT NULL, 
	category VARCHAR(50) NOT NULL, 
	type VARCHAR(50) NOT NULL, 
	is_read BOOL NOT NULL, 
	source_module VARCHAR(100), 
	entity_uid VARCHAR(100), 
	action_url VARCHAR(255), 
	channels_supported JSON NOT NULL, 
	read_at DATETIME, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(recipient_user_id) REFERENCES users (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organizations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_uid VARCHAR(36), 
	vritan_id VARCHAR(50), 
	name VARCHAR(255) NOT NULL, 
	registration_number VARCHAR(100), 
	organization_type VARCHAR(100), 
	email VARCHAR(255), 
	phone VARCHAR(50), 
	contact_email VARCHAR(255), 
	legal_name VARCHAR(255), 
	ownership VARCHAR(100), 
	specialties TEXT, 
	hospital_level VARCHAR(100), 
	abha_facility_id VARCHAR(100), 
	nabh_status VARCHAR(50), 
	nabl_status VARCHAR(50), 
	gst_number VARCHAR(50), 
	pan_number VARCHAR(50), 
	official_email VARCHAR(255), 
	official_phone VARCHAR(50), 
	emergency_contact VARCHAR(50), 
	district VARCHAR(100), 
	latitude VARCHAR(50), 
	longitude VARCHAR(50), 
	representative_name VARCHAR(255), 
	representative_designation VARCHAR(100), 
	representative_mobile VARCHAR(50), 
	representative_email VARCHAR(255), 
	verification_status VARCHAR(50) NOT NULL, 
	reg_cert_url VARCHAR(255), 
	nabh_cert_url VARCHAR(255), 
	gst_doc_url VARCHAR(255), 
	pan_doc_url VARCHAR(255), 
	hospital_license_url VARCHAR(255), 
	address TEXT, 
	city VARCHAR(100), 
	state VARCHAR(100), 
	country VARCHAR(100), 
	pincode VARCHAR(20), 
	logo_url VARCHAR(255), 
	website VARCHAR(255), 
	status VARCHAR(50) NOT NULL, 
	subscription_plan VARCHAR(100), 
	is_active BOOL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (name), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS patients (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	is_primary BOOL, 
	relationship_to_account VARCHAR(50), 
	patient_uid VARCHAR(50), 
	firebase_uid VARCHAR(128), 
	full_name VARCHAR(100), 
	mobile VARCHAR(20), 
	date_of_birth DATE, 
	gender VARCHAR(20), 
	blood_group VARCHAR(10), 
	email VARCHAR(255), 
	pin_code VARCHAR(20), 
	country VARCHAR(100), 
	state VARCHAR(100), 
	district VARCHAR(100), 
	mandal VARCHAR(100), 
	city VARCHAR(100), 
	municipality VARCHAR(100), 
	urban_rural VARCHAR(20), 
	emergency_contact_name VARCHAR(100), 
	emergency_contact_phone VARCHAR(50), 
	emergency_contact_relationship VARCHAR(50), 
	abha_id VARCHAR(100), 
	aadhaar_linked BOOL, 
	consent_status BOOL, 
	consent_terms BOOL, 
	consent_privacy BOOL, 
	consent_medical_storage BOOL, 
	consent_analytics BOOL, 
	consent_research BOOL, 
	consent_marketing BOOL, 
	height FLOAT, 
	weight FLOAT, 
	allergies TEXT, 
	profile_image_url VARCHAR(255), 
	address TEXT, 
	emergency_contact VARCHAR(100), 
	aadhaar_number VARCHAR(50), 
	insurance_provider VARCHAR(100), 
	insurance_policy_number VARCHAR(100), 
	created_at DATETIME DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacies (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER, 
	pharmacy_uid VARCHAR(36), 
	vritan_id VARCHAR(50), 
	name VARCHAR(255) NOT NULL, 
	drug_license_number VARCHAR(100) NOT NULL, 
	license_number VARCHAR(100), 
	gst_number VARCHAR(50), 
	owner_name VARCHAR(255), 
	owner_aadhaar_encrypted VARCHAR(255), 
	owner_pan_encrypted VARCHAR(255), 
	registered_pharmacist_name VARCHAR(255), 
	registered_pharmacist_license VARCHAR(100), 
	official_email VARCHAR(255), 
	phone VARCHAR(50), 
	address VARCHAR(255), 
	state VARCHAR(100), 
	district VARCHAR(100), 
	city VARCHAR(100), 
	pincode VARCHAR(20), 
	latitude VARCHAR(50), 
	longitude VARCHAR(50), 
	store_type VARCHAR(100), 
	is_24x7 BOOL, 
	home_delivery BOOL, 
	operating_hours VARCHAR(100), 
	logo_url VARCHAR(255), 
	verification_status VARCHAR(50) NOT NULL, 
	drug_license_doc_url VARCHAR(255), 
	gst_doc_url VARCHAR(255), 
	owner_id_doc_url VARCHAR(255), 
	pharmacist_license_doc_url VARCHAR(255), 
	store_image_url VARCHAR(255), 
	is_active BOOL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS access_requests (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	patient_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	expires_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ai_analysis_caches (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	patient_id INTEGER NOT NULL, 
	analysis_type VARCHAR(100) NOT NULL, 
	structured_data TEXT NOT NULL, 
	expires_at DATETIME, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS audit_logs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	event_id VARCHAR(64), 
	organization_id INTEGER, 
	user_id INTEGER, 
	event_type VARCHAR(100) NOT NULL, 
	entity_type VARCHAR(100) NOT NULL, 
	entity_id VARCHAR(100) NOT NULL, 
	action TEXT NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	ip_address VARCHAR(50), 
	hash VARCHAR(255), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS branches (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	branch_uid VARCHAR(36), 
	name VARCHAR(255) NOT NULL, 
	address TEXT, 
	latitude VARCHAR(50), 
	longitude VARCHAR(50), 
	phone VARCHAR(50), 
	email VARCHAR(255), 
	contact_phone VARCHAR(50), 
	status VARCHAR(50) NOT NULL, 
	is_active BOOL, 
	is_default BOOL NOT NULL, 
	admin_name VARCHAR(255), 
	admin_email VARCHAR(255), 
	admin_mobile VARCHAR(50), 
	verification_status VARCHAR(50), 
	email_verified BOOL, 
	email_verified_at DATETIME, 
	email_verification_token VARCHAR(64), 
	submitted_for_review_at DATETIME, 
	super_admin_approved BOOL, 
	approved_by INTEGER, 
	approved_at DATETIME, 
	rejection_reason TEXT, 
	correction_requested_at DATETIME, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(approved_by) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS doctor_availability_exceptions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	doctor_id INTEGER NOT NULL, 
	exception_date DATE NOT NULL, 
	exception_type VARCHAR(50) NOT NULL, 
	start_time VARCHAR(5), 
	end_time VARCHAR(5), 
	is_recurring BOOL NOT NULL, 
	recurrence_pattern VARCHAR(100), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS hospital_documents (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	document_type VARCHAR(100) NOT NULL, 
	document_url VARCHAR(255) NOT NULL, 
	status VARCHAR(50), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS hospital_verification_histories (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	from_status VARCHAR(50) NOT NULL, 
	to_status VARCHAR(50) NOT NULL, 
	admin_notes TEXT, 
	updated_by_admin_id INTEGER, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medical_records (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	patient_id INTEGER NOT NULL, 
	record_type VARCHAR(20) NOT NULL, 
	file_url VARCHAR(255) NOT NULL, 
	original_filename VARCHAR(255) NOT NULL, 
	uploaded_at DATETIME DEFAULT now(), 
	uploaded_by INTEGER NOT NULL, 
	notes TEXT, 
	extracted_text TEXT, 
	cleaned_text TEXT, 
	detected_medicines TEXT, 
	probable_conditions TEXT, 
	ai_structured_data TEXT, 
	confidence_score FLOAT, 
	ai_summary TEXT, 
	document_type VARCHAR(50), 
	classification_confidence FLOAT, 
	classification_reason TEXT, 
	ocr_quality_score FLOAT, 
	processing_time FLOAT, 
	ai_version VARCHAR(20), 
	schema_validation_passed BOOL, 
	validation_errors TEXT, 
	component_confidence TEXT, 
	ai_status VARCHAR(50), 
	document_title VARCHAR(255), 
	`condition` VARCHAR(255), 
	condition_status VARCHAR(50), 
	laboratory_id INTEGER, 
	technician_id INTEGER, 
	verification_status VARCHAR(50), 
	PRIMARY KEY (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(uploaded_by) REFERENCES users (id), 
	FOREIGN KEY(laboratory_id) REFERENCES laboratories (id), 
	FOREIGN KEY(technician_id) REFERENCES lab_technicians (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_labs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	laboratory_id INTEGER NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(laboratory_id) REFERENCES laboratories (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_pharmacies (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	pharmacy_id INTEGER NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(pharmacy_id) REFERENCES pharmacies (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_settings (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	timezone VARCHAR(50), 
	currency VARCHAR(10), 
	appointment_slot_duration INTEGER, 
	features JSON, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (organization_id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacy_inventory_batches (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	pharmacy_id INTEGER NOT NULL, 
	product_key VARCHAR(64) NOT NULL, 
	medicine_name VARCHAR(255) NOT NULL, 
	strength VARCHAR(100) NOT NULL, 
	batch_number VARCHAR(80) NOT NULL, 
	expires_on DATE NOT NULL, 
	received_quantity INTEGER NOT NULL, 
	quantity_on_hand INTEGER NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_pharmacy_product_batch UNIQUE (pharmacy_id, product_key, batch_number), 
	CONSTRAINT ck_pharmacy_batch_quantity CHECK (quantity_on_hand >= 0 AND quantity_on_hand <= received_quantity), 
	FOREIGN KEY(pharmacy_id) REFERENCES pharmacies (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescriptions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	prescription_id VARCHAR(50) NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	patient_id INTEGER NOT NULL, 
	chief_complaint TEXT, 
	clinical_findings TEXT, 
	diagnosis TEXT NOT NULL, 
	symptoms TEXT NOT NULL, 
	notes TEXT, 
	doctor_advice TEXT, 
	lifestyle_recommendations TEXT, 
	follow_up_notes TEXT, 
	follow_up_date DATE, 
	status VARCHAR(20) NOT NULL, 
	vitals_blood_pressure VARCHAR(50), 
	vitals_heart_rate INTEGER, 
	vitals_temperature FLOAT, 
	vitals_sp02 INTEGER, 
	vitals_height FLOAT, 
	vitals_weight FLOAT, 
	vitals_bmi FLOAT, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	created_by INTEGER NOT NULL, 
	updated_by INTEGER, 
	deleted_at DATETIME, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id) ON DELETE CASCADE, 
	FOREIGN KEY(patient_id) REFERENCES patients (id) ON DELETE CASCADE, 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS appointment_slots (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	slot_uid VARCHAR(36), 
	doctor_id INTEGER NOT NULL, 
	branch_id INTEGER, 
	date DATE NOT NULL, 
	start_time VARCHAR(5) NOT NULL, 
	end_time VARCHAR(5) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS branch_documents (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	branch_id INTEGER NOT NULL, 
	document_type VARCHAR(100) NOT NULL, 
	file_path VARCHAR(255) NOT NULL, 
	original_filename VARCHAR(255) NOT NULL, 
	uploaded_by INTEGER NOT NULL, 
	uploaded_at DATETIME DEFAULT now(), 
	verification_status VARCHAR(50), 
	verified_by INTEGER, 
	verified_at DATETIME, 
	rejection_reason TEXT, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(uploaded_by) REFERENCES users (id), 
	FOREIGN KEY(verified_by) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS branch_laboratory_affiliations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	branch_id INTEGER NOT NULL, 
	laboratory_id INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	updated_by INTEGER NOT NULL, 
	updated_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_branch_laboratory UNIQUE (branch_id, laboratory_id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(laboratory_id) REFERENCES laboratories (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS departments (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	department_uid VARCHAR(36), 
	branch_id INTEGER, 
	name VARCHAR(255) NOT NULL, 
	description TEXT, 
	is_active BOOL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS doctor_availabilities (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	doctor_id INTEGER NOT NULL, 
	branch_id INTEGER, 
	day_of_week INTEGER NOT NULL, 
	start_time VARCHAR(5) NOT NULL, 
	end_time VARCHAR(5) NOT NULL, 
	slot_duration_minutes INTEGER, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_memberships (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	branch_id INTEGER, 
	`role` VARCHAR(50) NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_activities (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	prescription_id INTEGER NOT NULL, 
	activity_type VARCHAR(50) NOT NULL, 
	description TEXT NOT NULL, 
	timestamp DATETIME DEFAULT now(), 
	actor_id INTEGER NOT NULL, 
	actor_role VARCHAR(50) NOT NULL, 
	actor_name VARCHAR(100) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(prescription_id) REFERENCES prescriptions (id) ON DELETE CASCADE, 
	FOREIGN KEY(actor_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_audit_logs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	prescription_id INTEGER NOT NULL, 
	field_name VARCHAR(100) NOT NULL, 
	old_value TEXT, 
	new_value TEXT, 
	timestamp DATETIME DEFAULT now(), 
	editor_id INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(prescription_id) REFERENCES prescriptions (id) ON DELETE CASCADE, 
	FOREIGN KEY(editor_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_medicines (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	prescription_id INTEGER NOT NULL, 
	medicine_name VARCHAR(255) NOT NULL, 
	strength VARCHAR(100) NOT NULL, 
	unit VARCHAR(50) NOT NULL, 
	quantity INTEGER NOT NULL, 
	route VARCHAR(100) NOT NULL, 
	frequency VARCHAR(100) NOT NULL, 
	duration VARCHAR(100) NOT NULL, 
	food_instruction VARCHAR(100) NOT NULL, 
	special_instruction TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(prescription_id) REFERENCES prescriptions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_verifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	medical_record_id INTEGER, 
	prescription_id INTEGER, 
	verification_id VARCHAR(100) NOT NULL, 
	token_hash VARCHAR(255), 
	status VARCHAR(50) NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	expires_at DATETIME, 
	revoked_at DATETIME, 
	created_by INTEGER NOT NULL, 
	last_verified_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(medical_record_id) REFERENCES medical_records (id), 
	FOREIGN KEY(prescription_id) REFERENCES prescriptions (id), 
	FOREIGN KEY(created_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS appointment_slot_locks (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	slot_id INTEGER NOT NULL, 
	patient_id INTEGER NOT NULL, 
	locked_at DATETIME NOT NULL DEFAULT now(), 
	expires_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slot_id), 
	FOREIGN KEY(slot_id) REFERENCES appointment_slots (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS appointments (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	appointment_uid VARCHAR(36), 
	token_number VARCHAR(50), 
	patient_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	branch_id INTEGER, 
	department_id INTEGER, 
	slot_id INTEGER NOT NULL, 
	appointment_type VARCHAR(50) NOT NULL, 
	consultation_mode VARCHAR(50) NOT NULL, 
	meeting_link VARCHAR(255), 
	abha_id VARCHAR(50), 
	consent_id VARCHAR(50), 
	ehr_reference VARCHAR(255), 
	payment_status VARCHAR(50), 
	insurance_status VARCHAR(50), 
	status VARCHAR(50) NOT NULL, 
	completed_at DATETIME, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(slot_id) REFERENCES appointment_slots (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS branch_doctor_affiliations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	branch_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	department_id INTEGER, 
	employment_type VARCHAR(50), 
	status VARCHAR(50), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(doctor_id) REFERENCES users (id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS doctor_profiles (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	doctor_uid VARCHAR(36), 
	doctor_id INTEGER NOT NULL, 
	department_id INTEGER, 
	consultation_fee FLOAT, 
	languages VARCHAR(255), 
	qualification VARCHAR(255), 
	rating FLOAT, 
	buffer_minutes INTEGER NOT NULL, 
	max_appointments_per_day INTEGER NOT NULL, 
	advance_booking_window_days INTEGER NOT NULL, 
	cancellation_notice_hours INTEGER NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (doctor_id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS doctor_transfer_requests (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	from_branch_id INTEGER, 
	to_branch_id INTEGER NOT NULL, 
	department_id INTEGER, 
	status VARCHAR(50), 
	token_hash VARCHAR(64) NOT NULL, 
	requested_by_id INTEGER NOT NULL, 
	expires_at DATETIME NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(doctor_id) REFERENCES users (id), 
	FOREIGN KEY(from_branch_id) REFERENCES branches (id), 
	FOREIGN KEY(to_branch_id) REFERENCES branches (id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(requested_by_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_employee_assignments (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id INTEGER NOT NULL, 
	organization_id INTEGER NOT NULL, 
	branch_id INTEGER NOT NULL, 
	department_id INTEGER, 
	designation VARCHAR(100), 
	`role` ENUM('DOCTOR','PHARMACIST','NURSE','LAB_TECHNICIAN','ADMIN','BRANCH_ADMIN','STAFF') NOT NULL, 
	employment_type ENUM('EMPLOYED','VISITING','CONTRACT') NOT NULL, 
	status VARCHAR(50), 
	custom_permissions JSON, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS organization_invitations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	organization_id INTEGER NOT NULL, 
	branch_id INTEGER NOT NULL, 
	department_id INTEGER, 
	designation VARCHAR(100), 
	email VARCHAR(255) NOT NULL, 
	`role` ENUM('DOCTOR','PHARMACIST','NURSE','LAB_TECHNICIAN','ADMIN','BRANCH_ADMIN','STAFF') NOT NULL, 
	invite_token_hash VARCHAR(64) NOT NULL, 
	status ENUM('PENDING','ACCEPTED','DECLINED','EXPIRED','CANCELLED','SUPERSEDED') NOT NULL, 
	expires_at DATETIME NOT NULL, 
	accepted_at DATETIME, 
	invited_by_id INTEGER NOT NULL, 
	accepted_by_id INTEGER, 
	custom_permissions JSON, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(department_id) REFERENCES departments (id), 
	FOREIGN KEY(invited_by_id) REFERENCES users (id), 
	FOREIGN KEY(accepted_by_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS appointment_histories (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	appointment_id INTEGER NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	notes TEXT, 
	changed_by INTEGER NOT NULL, 
	changed_at DATETIME DEFAULT now(), 
	PRIMARY KEY (id), 
	FOREIGN KEY(appointment_id) REFERENCES appointments (id), 
	FOREIGN KEY(changed_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS follow_ups (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	parent_appointment_id INTEGER NOT NULL, 
	recommended_date DATE NOT NULL, 
	notes TEXT, 
	status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(parent_appointment_id) REFERENCES appointments (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lab_orders (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_uid VARCHAR(36), 
	appointment_id INTEGER, 
	patient_id INTEGER, 
	doctor_id INTEGER, 
	status VARCHAR(50) NOT NULL, 
	priority VARCHAR(50) NOT NULL, 
	notes TEXT, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(appointment_id) REFERENCES appointments (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medical_timeline_events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	patient_id INTEGER NOT NULL, 
	appointment_id INTEGER, 
	event_type VARCHAR(100) NOT NULL, 
	event_data TEXT, 
	event_date DATETIME DEFAULT now(), 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(appointment_id) REFERENCES appointments (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacy_orders (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_uid VARCHAR(36), 
	appointment_id INTEGER, 
	patient_id INTEGER, 
	doctor_id INTEGER, 
	source VARCHAR(50) NOT NULL, 
	external_patient_name VARCHAR(255), 
	external_doctor_name VARCHAR(255), 
	external_hospital_name VARCHAR(255), 
	status VARCHAR(50) NOT NULL, 
	notes TEXT, 
	dispensed_at DATETIME, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(appointment_id) REFERENCES appointments (id), 
	FOREIGN KEY(patient_id) REFERENCES patients (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS diagnostic_order_assignments (
	order_id INTEGER NOT NULL, 
	laboratory_id INTEGER NOT NULL, 
	doctor_id INTEGER NOT NULL, 
	organization_id INTEGER, 
	branch_id INTEGER, 
	request_id VARCHAR(36) NOT NULL, 
	request_fingerprint VARCHAR(64) NOT NULL, 
	report_id INTEGER, 
	PRIMARY KEY (order_id), 
	CONSTRAINT uq_diagnostic_doctor_request UNIQUE (doctor_id, request_id), 
	CONSTRAINT uq_diagnostic_report UNIQUE (report_id), 
	FOREIGN KEY(order_id) REFERENCES lab_orders (id), 
	FOREIGN KEY(laboratory_id) REFERENCES laboratories (id), 
	FOREIGN KEY(doctor_id) REFERENCES doctors (user_id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id), 
	FOREIGN KEY(branch_id) REFERENCES branches (id), 
	FOREIGN KEY(report_id) REFERENCES medical_records (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lab_order_items (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	category VARCHAR(100) NOT NULL, 
	test_name VARCHAR(255) NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES lab_orders (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacy_order_items (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	medicine_name VARCHAR(255) NOT NULL, 
	strength VARCHAR(50), 
	dosage VARCHAR(100), 
	frequency VARCHAR(100), 
	duration_days INTEGER, 
	quantity_prescribed INTEGER NOT NULL, 
	quantity_dispensed INTEGER NOT NULL, 
	instructions TEXT, 
	availability_status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(order_id) REFERENCES pharmacy_orders (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacy_prescription_orders (
	order_id INTEGER NOT NULL, 
	prescription_id INTEGER NOT NULL, 
	pharmacy_id INTEGER NOT NULL, 
	verification_id INTEGER NOT NULL, 
	PRIMARY KEY (order_id), 
	FOREIGN KEY(order_id) REFERENCES pharmacy_orders (id), 
	UNIQUE (prescription_id), 
	FOREIGN KEY(prescription_id) REFERENCES prescriptions (id), 
	FOREIGN KEY(pharmacy_id) REFERENCES pharmacies (id), 
	FOREIGN KEY(verification_id) REFERENCES prescription_verifications (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS result_verifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	verified_by_id INTEGER NOT NULL, 
	verified_time DATETIME NOT NULL, 
	comments TEXT, 
	status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (order_id), 
	FOREIGN KEY(order_id) REFERENCES lab_orders (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sample_collections (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	collection_time DATETIME, 
	technician_id INTEGER, 
	sample_type VARCHAR(100) NOT NULL, 
	barcode VARCHAR(100), 
	status VARCHAR(50) NOT NULL, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (order_id), 
	FOREIGN KEY(order_id) REFERENCES lab_orders (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS diagnostic_result_versions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	report_id INTEGER NOT NULL, 
	version INTEGER NOT NULL, 
	revision INTEGER NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	panels JSON NOT NULL, 
	change_reason VARCHAR(500), 
	updated_by INTEGER NOT NULL, 
	reviewed_by INTEGER, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	finalized_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_diagnostic_result_version UNIQUE (order_id, version), 
	FOREIGN KEY(order_id) REFERENCES diagnostic_order_assignments (order_id), 
	FOREIGN KEY(report_id) REFERENCES medical_records (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(reviewed_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lab_results (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	item_id INTEGER NOT NULL, 
	parameter_name VARCHAR(255) NOT NULL, 
	value VARCHAR(255) NOT NULL, 
	unit VARCHAR(50), 
	reference_range VARCHAR(100), 
	flag VARCHAR(50), 
	remarks TEXT, 
	is_deleted BOOL NOT NULL, 
	created_at DATETIME DEFAULT now(), 
	updated_at DATETIME DEFAULT now(), 
	deleted_at DATETIME, 
	created_by INTEGER, 
	updated_by INTEGER, 
	deleted_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(item_id) REFERENCES lab_order_items (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(deleted_by) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS pharmacy_dispense_receipts (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	order_id INTEGER NOT NULL, 
	request_id VARCHAR(36) NOT NULL, 
	actor_id INTEGER NOT NULL, 
	quantities JSON NOT NULL, 
	batch_allocations JSON NOT NULL, 
	order_status VARCHAR(50) NOT NULL, 
	created_at DATETIME NOT NULL DEFAULT now(), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_pharmacy_dispense_request UNIQUE (order_id, request_id), 
	FOREIGN KEY(order_id) REFERENCES pharmacy_prescription_orders (order_id), 
	FOREIGN KEY(actor_id) REFERENCES users (id)
)ENGINE=InnoDB CHARSET=utf8mb4;

CREATE UNIQUE INDEX IF NOT EXISTS ix_admins_email ON admins (email);

CREATE INDEX IF NOT EXISTS ix_admins_id ON admins (id);

CREATE INDEX IF NOT EXISTS ix_laboratories_id ON laboratories (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_laboratories_license_number ON laboratories (license_number);

CREATE UNIQUE INDEX IF NOT EXISTS ix_laboratories_vritan_id ON laboratories (vritan_id);

CREATE INDEX IF NOT EXISTS ix_medicines_master_id ON medicines_master (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_medicines_master_name ON medicines_master (name);

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_firebase_uid ON users (firebase_uid);

CREATE INDEX IF NOT EXISTS ix_users_id ON users (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone_number ON users (phone_number);

CREATE UNIQUE INDEX IF NOT EXISTS ix_users_vritan_id ON users (vritan_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctors_email ON doctors (email);

CREATE INDEX IF NOT EXISTS ix_doctors_hospital_vritan_id ON doctors (hospital_vritan_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctors_medical_license_number ON doctors (medical_license_number);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctors_phone ON doctors (phone);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctors_vritan_id ON doctors (vritan_id);

CREATE INDEX IF NOT EXISTS ix_email_verification_tokens_id ON email_verification_tokens (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_email_verification_tokens_token ON email_verification_tokens (token);

CREATE UNIQUE INDEX IF NOT EXISTS ix_government_authorities_authority_uid ON government_authorities (authority_uid);

CREATE INDEX IF NOT EXISTS ix_government_authorities_id ON government_authorities (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_government_authorities_official_email ON government_authorities (official_email);

CREATE UNIQUE INDEX IF NOT EXISTS ix_government_authorities_vritan_id ON government_authorities (vritan_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_lab_technicians_email ON lab_technicians (email);

CREATE INDEX IF NOT EXISTS ix_lab_technicians_id ON lab_technicians (id);

CREATE INDEX IF NOT EXISTS ix_notification_preferences_id ON notification_preferences (id);

CREATE INDEX IF NOT EXISTS ix_notifications_id ON notifications (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_notifications_notification_uid ON notifications (notification_uid);

CREATE INDEX IF NOT EXISTS ix_notifications_recipient_user_id ON notifications (recipient_user_id);

CREATE INDEX IF NOT EXISTS ix_notifications_user_id ON notifications (user_id);

CREATE INDEX IF NOT EXISTS ix_organizations_id ON organizations (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_organizations_organization_uid ON organizations (organization_uid);

CREATE UNIQUE INDEX IF NOT EXISTS ix_organizations_vritan_id ON organizations (vritan_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_patients_firebase_uid ON patients (firebase_uid);

CREATE INDEX IF NOT EXISTS ix_patients_id ON patients (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_patients_mobile ON patients (mobile);

CREATE UNIQUE INDEX IF NOT EXISTS ix_patients_patient_uid ON patients (patient_uid);

CREATE UNIQUE INDEX IF NOT EXISTS ix_pharmacies_drug_license_number ON pharmacies (drug_license_number);

CREATE INDEX IF NOT EXISTS ix_pharmacies_id ON pharmacies (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_pharmacies_pharmacy_uid ON pharmacies (pharmacy_uid);

CREATE UNIQUE INDEX IF NOT EXISTS ix_pharmacies_vritan_id ON pharmacies (vritan_id);

CREATE INDEX IF NOT EXISTS ix_access_requests_doctor_id ON access_requests (doctor_id);

CREATE INDEX IF NOT EXISTS ix_access_requests_id ON access_requests (id);

CREATE INDEX IF NOT EXISTS ix_access_requests_patient_id ON access_requests (patient_id);

CREATE INDEX IF NOT EXISTS ix_ai_analysis_caches_id ON ai_analysis_caches (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_audit_logs_event_id ON audit_logs (event_id);

CREATE INDEX IF NOT EXISTS ix_audit_logs_event_type ON audit_logs (event_type);

CREATE INDEX IF NOT EXISTS ix_audit_logs_id ON audit_logs (id);

CREATE INDEX IF NOT EXISTS ix_audit_logs_organization_id ON audit_logs (organization_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_branches_branch_uid ON branches (branch_uid);

CREATE UNIQUE INDEX IF NOT EXISTS ix_branches_email_verification_token ON branches (email_verification_token);

CREATE INDEX IF NOT EXISTS ix_branches_id ON branches (id);

CREATE INDEX IF NOT EXISTS ix_doctor_availability_exceptions_id ON doctor_availability_exceptions (id);

CREATE INDEX IF NOT EXISTS ix_hospital_documents_id ON hospital_documents (id);

CREATE INDEX IF NOT EXISTS ix_hospital_verification_histories_id ON hospital_verification_histories (id);

CREATE INDEX IF NOT EXISTS ix_medical_records_id ON medical_records (id);

CREATE INDEX IF NOT EXISTS ix_medical_records_patient_id ON medical_records (patient_id);

CREATE INDEX IF NOT EXISTS ix_organization_labs_id ON organization_labs (id);

CREATE INDEX IF NOT EXISTS ix_organization_pharmacies_id ON organization_pharmacies (id);

CREATE INDEX IF NOT EXISTS ix_organization_settings_id ON organization_settings (id);

CREATE INDEX IF NOT EXISTS ix_prescriptions_created_at ON prescriptions (created_at);

CREATE INDEX IF NOT EXISTS ix_prescriptions_doctor_id ON prescriptions (doctor_id);

CREATE INDEX IF NOT EXISTS ix_prescriptions_id ON prescriptions (id);

CREATE INDEX IF NOT EXISTS ix_prescriptions_patient_id ON prescriptions (patient_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_prescriptions_prescription_id ON prescriptions (prescription_id);

CREATE INDEX IF NOT EXISTS ix_appointment_slots_id ON appointment_slots (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_appointment_slots_slot_uid ON appointment_slots (slot_uid);

CREATE INDEX IF NOT EXISTS ix_branch_documents_branch_id ON branch_documents (branch_id);

CREATE INDEX IF NOT EXISTS ix_branch_documents_id ON branch_documents (id);

CREATE INDEX IF NOT EXISTS ix_branch_laboratory_status ON branch_laboratory_affiliations (laboratory_id, status);

CREATE UNIQUE INDEX IF NOT EXISTS ix_departments_department_uid ON departments (department_uid);

CREATE INDEX IF NOT EXISTS ix_departments_id ON departments (id);

CREATE INDEX IF NOT EXISTS ix_doctor_availabilities_id ON doctor_availabilities (id);

CREATE INDEX IF NOT EXISTS ix_organization_memberships_id ON organization_memberships (id);

CREATE INDEX IF NOT EXISTS ix_prescription_activities_id ON prescription_activities (id);

CREATE INDEX IF NOT EXISTS ix_prescription_activities_prescription_id ON prescription_activities (prescription_id);

CREATE INDEX IF NOT EXISTS ix_prescription_audit_logs_id ON prescription_audit_logs (id);

CREATE INDEX IF NOT EXISTS ix_prescription_audit_logs_prescription_id ON prescription_audit_logs (prescription_id);

CREATE INDEX IF NOT EXISTS ix_prescription_medicines_id ON prescription_medicines (id);

CREATE INDEX IF NOT EXISTS ix_prescription_medicines_prescription_id ON prescription_medicines (prescription_id);

CREATE INDEX IF NOT EXISTS ix_prescription_verifications_id ON prescription_verifications (id);

CREATE INDEX IF NOT EXISTS ix_prescription_verifications_medical_record_id ON prescription_verifications (medical_record_id);

CREATE INDEX IF NOT EXISTS ix_prescription_verifications_prescription_id ON prescription_verifications (prescription_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_prescription_verifications_verification_id ON prescription_verifications (verification_id);

CREATE INDEX IF NOT EXISTS ix_appointment_slot_locks_id ON appointment_slot_locks (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_appointments_appointment_uid ON appointments (appointment_uid);

CREATE INDEX IF NOT EXISTS ix_appointments_id ON appointments (id);

CREATE INDEX IF NOT EXISTS ix_branch_doctor_affiliations_id ON branch_doctor_affiliations (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctor_profiles_doctor_uid ON doctor_profiles (doctor_uid);

CREATE INDEX IF NOT EXISTS ix_doctor_profiles_id ON doctor_profiles (id);

CREATE INDEX IF NOT EXISTS ix_doctor_transfer_requests_doctor_id ON doctor_transfer_requests (doctor_id);

CREATE INDEX IF NOT EXISTS ix_doctor_transfer_requests_id ON doctor_transfer_requests (id);

CREATE INDEX IF NOT EXISTS ix_doctor_transfer_requests_organization_id ON doctor_transfer_requests (organization_id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_doctor_transfer_requests_token_hash ON doctor_transfer_requests (token_hash);

CREATE INDEX IF NOT EXISTS ix_organization_employee_assignments_id ON organization_employee_assignments (id);

CREATE INDEX IF NOT EXISTS ix_organization_employee_assignments_organization_id ON organization_employee_assignments (organization_id);

CREATE INDEX IF NOT EXISTS ix_organization_employee_assignments_user_id ON organization_employee_assignments (user_id);

CREATE INDEX IF NOT EXISTS ix_organization_invitations_email ON organization_invitations (email);

CREATE INDEX IF NOT EXISTS ix_organization_invitations_id ON organization_invitations (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_organization_invitations_invite_token_hash ON organization_invitations (invite_token_hash);

CREATE INDEX IF NOT EXISTS ix_organization_invitations_organization_id ON organization_invitations (organization_id);

CREATE INDEX IF NOT EXISTS ix_organization_invitations_status ON organization_invitations (status);

CREATE INDEX IF NOT EXISTS ix_appointment_histories_id ON appointment_histories (id);

CREATE INDEX IF NOT EXISTS ix_follow_ups_id ON follow_ups (id);

CREATE INDEX IF NOT EXISTS ix_lab_orders_id ON lab_orders (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_lab_orders_order_uid ON lab_orders (order_uid);

CREATE INDEX IF NOT EXISTS ix_medical_timeline_events_id ON medical_timeline_events (id);

CREATE INDEX IF NOT EXISTS ix_pharmacy_orders_id ON pharmacy_orders (id);

CREATE UNIQUE INDEX IF NOT EXISTS ix_pharmacy_orders_order_uid ON pharmacy_orders (order_uid);

CREATE INDEX IF NOT EXISTS ix_diagnostic_lab_order ON diagnostic_order_assignments (laboratory_id, order_id);

CREATE INDEX IF NOT EXISTS ix_diagnostic_org_branch ON diagnostic_order_assignments (organization_id, branch_id);

CREATE INDEX IF NOT EXISTS ix_lab_order_items_id ON lab_order_items (id);

CREATE INDEX IF NOT EXISTS ix_pharmacy_order_items_id ON pharmacy_order_items (id);

CREATE INDEX IF NOT EXISTS ix_pharmacy_prescription_orders_pharmacy_id ON pharmacy_prescription_orders (pharmacy_id);

CREATE INDEX IF NOT EXISTS ix_result_verifications_id ON result_verifications (id);

CREATE INDEX IF NOT EXISTS ix_sample_collections_id ON sample_collections (id);

CREATE INDEX IF NOT EXISTS ix_lab_results_id ON lab_results (id);

CREATE TABLE IF NOT EXISTS vritan_provider_usage (
    provider VARCHAR(24) NOT NULL,
    period DATE NOT NULL,
    used INT NOT NULL,
    PRIMARY KEY (provider, period)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
