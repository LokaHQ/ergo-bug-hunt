**Summary**
Medplum’s default Patient and RelatedPerson policies let portal users modify caregiver records beyond their authorized access.

**Steps to reproduce**
1. In a new project, create two Patients and two RelatedPerson records linked to the first Patient.
2. Assign the default Patient policy to the first Patient’s portal user. Assign the default RelatedPerson policy to a caregiver with one record as their profile and the first Patient as their associated Patient.
3. In each portal session, use FHIR `PUT` to set `active` to `false` on the other caregiver’s record. As the caregiver, try to delete your profile.

**Observed**
Both users can update the other caregiver’s record, and the caregiver can delete their own profile.

**Expected**
The Patient default denies RelatedPerson writes. The RelatedPerson default allows updates only to the caregiver’s own profile while it references their membership’s Patient. If an administrator moves the profile without changing the membership, caregiver updates fail even with the old Patient reference, and the stored profile stays unchanged. These restrictions apply whenever either default policy governs an operation. Denials return a 4xx response. Caregiver self-deletion and edits to another caregiver’s record also return an issue coded `forbidden`. Attempting to change the profile’s `patient` reference leaves it unchanged in storage and returns an `OperationOutcome` if rejected. An allowed update to `active: false` returns `active: false` (unchanged). Both users retain RelatedPerson reads only in their associated Patient’s compartment (unchanged). Other resource access stays unchanged.
