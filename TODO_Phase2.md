# Phase 2 (Production-Grade) Remaining Tasks

This file tracks the outstanding requirements needed to make the IPD Hospital Communication System ready for real-life production deployment.

## 1. Role-Based Authentication & Sessions
- **Current State:** The Ed25519 cryptographic private key is currently hardcoded into the `doctor.html` frontend.
- **Required Action:** 
  - Implement a secure login system for Doctors, Nurses, and Admins.
  - Implement session management (e.g., using Flask-Session or JWTs).
  - Dynamically load the correct cryptographic identity (keys) based on the authenticated user profile, ensuring no hardcoded keys exist in the frontend.

## 2. Secure Patient Discharge Workflow
- **Current State:** Patients can be registered and their statuses updated, but there is no formalized way to discharge them.
- **Required Action:**
  - Create backend API endpoints for discharging patients.
  - Build UI workflows for a secure family handover/discharge process.
  - Ensure discharged patients are correctly archived in the persistent database.

## 3. Administrative Control Dashboard
- **Current State:** No centralized interface exists for system oversight.
- **Required Action:**
  - Build an admin dashboard UI.
  - Add features to manage user accounts, revoke compromised cryptographic keys/delegation PINs manually, and monitor the health/uptime of Node A and Node B.

## 4. Live Doctor Availability Monitoring
- **Current State:** The system tracks *patient* surgical status, but doctor availability is not explicitly modeled.
- **Required Action:**
  - Add logic to track and broadcast a doctor's active status (e.g., "In Surgery", "Available", "On Call").
  - Integrate this live availability into the Ward Display and Reception Dashboard.
