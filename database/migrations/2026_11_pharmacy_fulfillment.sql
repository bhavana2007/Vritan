-- Apply after database review and approval. This migration creates tables without backfilling existing orders.
CREATE TABLE IF NOT EXISTS pharmacy_prescription_orders (
    order_id INT NOT NULL PRIMARY KEY,
    prescription_id INT NOT NULL UNIQUE,
    pharmacy_id INT NOT NULL,
    verification_id INT NOT NULL,
    INDEX ix_pharmacy_prescription_orders_pharmacy_id (pharmacy_id),
    FOREIGN KEY (order_id) REFERENCES pharmacy_orders(id),
    FOREIGN KEY (prescription_id) REFERENCES prescriptions(id),
    FOREIGN KEY (pharmacy_id) REFERENCES pharmacies(id),
    FOREIGN KEY (verification_id) REFERENCES prescription_verifications(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS pharmacy_inventory_batches (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    pharmacy_id INT NOT NULL,
    product_key VARCHAR(64) NOT NULL,
    medicine_name VARCHAR(255) NOT NULL,
    strength VARCHAR(100) NOT NULL,
    batch_number VARCHAR(80) NOT NULL,
    expires_on DATE NOT NULL,
    received_quantity INT NOT NULL,
    quantity_on_hand INT NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    deleted_at DATETIME,
    created_by INT,
    updated_by INT,
    deleted_by INT,
    FOREIGN KEY (pharmacy_id) REFERENCES pharmacies(id),
    FOREIGN KEY (created_by) REFERENCES users(id),
    FOREIGN KEY (updated_by) REFERENCES users(id),
    FOREIGN KEY (deleted_by) REFERENCES users(id),
    CONSTRAINT uq_pharmacy_product_batch UNIQUE (pharmacy_id, product_key, batch_number),
    CONSTRAINT ck_pharmacy_batch_quantity CHECK (quantity_on_hand >= 0 AND quantity_on_hand <= received_quantity)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS pharmacy_dispense_receipts (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    actor_id INT NOT NULL,
    quantities JSON NOT NULL,
    batch_allocations JSON NOT NULL,
    order_status VARCHAR(50) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (order_id) REFERENCES pharmacy_prescription_orders(order_id),
    FOREIGN KEY (actor_id) REFERENCES users(id),
    CONSTRAINT uq_pharmacy_dispense_request UNIQUE (order_id, request_id)
) ENGINE=InnoDB;
