-- SQLite schema generated with Django sqlmigrate for the database application.

-- For a working system run python manage.py migrate in the source directory.

-- Foreign keys to auth_user depend on Django authentication migrations.

-- The application also requires contenttypes and sessions migrations.

-- 0001_initial

BEGIN;
--
-- Create model AuditEvent
--
CREATE TABLE "audit_events" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "action" varchar(64) NOT NULL, "object_id" varchar(100) NOT NULL, "details" text NOT NULL CHECK ((JSON_VALID("details") OR "details" IS NULL)), "created_at" datetime NOT NULL, "actor_id" integer NULL REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED);
--
-- Create model ImportBatch
--
CREATE TABLE "import_batches" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "fingerprint" varchar(64) NOT NULL UNIQUE, "source_name" varchar(200) NOT NULL, "source_hash" varchar(64) NOT NULL, "duplicate_policy" varchar(20) NOT NULL, "date_format" varchar(32) NOT NULL, "summary" text NOT NULL CHECK ((JSON_VALID("summary") OR "summary" IS NULL)), "created_at" datetime NOT NULL, "actor_id" integer NULL REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED);
--
-- Create model Item
--
CREATE TABLE "items" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "name" varchar(200) NOT NULL UNIQUE, CONSTRAINT "item_name_not_blank" CHECK (NOT ("name" = '')));
--
-- Create model Member
--
CREATE TABLE "members" ("member_number" varchar(64) NOT NULL PRIMARY KEY, CONSTRAINT "member_not_blank" CHECK (NOT ("member_number" = '')));
--
-- Create model BasketTransaction
--
CREATE TABLE "transactions" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "date" date NOT NULL, "member_number" varchar(64) NOT NULL REFERENCES "members" ("member_number") DEFERRABLE INITIALLY DEFERRED);
--
-- Create model BasketItem
--
CREATE TABLE "basket_items" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "source_row" integer unsigned NOT NULL CHECK ("source_row" >= 0), "version" integer unsigned NOT NULL CHECK ("version" >= 0), "transaction_id" bigint NOT NULL REFERENCES "transactions" ("id") DEFERRABLE INITIALLY DEFERRED, "item_id" bigint NOT NULL REFERENCES "items" ("id") DEFERRABLE INITIALLY DEFERRED, CONSTRAINT "record_version_positive" CHECK ("version" >= 1));
--
-- Create constraint one_member_date_basket on model baskettransaction
--
CREATE TABLE "new__transactions" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "date" date NOT NULL, "member_number" varchar(64) NOT NULL REFERENCES "members" ("member_number") DEFERRABLE INITIALLY DEFERRED, CONSTRAINT "one_member_date_basket" UNIQUE ("member_number", "date"));
INSERT INTO "new__transactions" ("id", "date", "member_number") SELECT "id", "date", "member_number" FROM "transactions";
DROP TABLE "transactions";
ALTER TABLE "new__transactions" RENAME TO "transactions";
CREATE INDEX "audit_events_actor_id_cb119348" ON "audit_events" ("actor_id");
CREATE INDEX "import_batches_actor_id_57f87d06" ON "import_batches" ("actor_id");
CREATE INDEX "basket_items_transaction_id_eee39171" ON "basket_items" ("transaction_id");
CREATE INDEX "basket_items_item_id_408d3201" ON "basket_items" ("item_id");
CREATE INDEX "transactions_date_ec2ce9b4" ON "transactions" ("date");
CREATE INDEX "transactions_member_number_d7ef935d" ON "transactions" ("member_number");
COMMIT;

-- 0002_importoperation

BEGIN;
--
-- Create model ImportOperation
--
CREATE TABLE "import_operations" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "token_hash" varchar(64) NOT NULL UNIQUE, "created_at" datetime NOT NULL, "actor_id" integer NULL REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED);
CREATE INDEX "import_operations_actor_id_6c55388e" ON "import_operations" ("actor_id");
COMMIT;

-- 0003_datasetrevision

BEGIN;
--
-- Create model DatasetRevision
--
CREATE TABLE "dataset_revision" ("id" integer NOT NULL PRIMARY KEY AUTOINCREMENT, "token" char(32) NOT NULL, CONSTRAINT "one_dataset_revision" CHECK ("id" = 1));
--
-- Raw Python operation
--
-- THIS OPERATION CANNOT BE WRITTEN AS SQL
COMMIT;
