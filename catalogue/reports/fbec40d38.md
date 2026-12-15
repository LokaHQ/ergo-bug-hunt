**Summary**
DICOMweb uploads leave the stored image bytes without a link to the DICOM instance that should provide their security context.

**Steps to reproduce**
1. Use an authenticated DICOMweb client with permission to upload instances and read the resulting FHIR resources. Use a project with `Project.checkReferencesOnWrite` set to `true`.
2. Send a STOW-RS POST containing one valid DICOM instance in a new study and series, with a SOP Instance UID not already stored in the project.
3. Search for the resulting `DicomInstance` using `sop-instance-uid=<instance UID>`. Read the `Binary` referenced by `DicomInstance.raw` with `Accept: application/fhir+json`.

**Observed**
The stored `Binary` has no `securityContext` reference.

**Expected**
With reference checking on write enabled or disabled, `Binary.securityContext.reference` is exactly `DicomInstance/<FHIR instance ID>` for the instance whose `raw` references that `Binary`.

- *Unchanged* The valid STOW-RS upload returns HTTP 200 with reference checking on write enabled or disabled. The response includes the uploaded SOP Class UID and SOP Instance UID.
- *Unchanged* The DICOMweb study query returns HTTP 200 and reports the uploaded series modality as the study's sole modality. The study's series and instance counts each have `Value` equal to `["1"]`.
- *Unchanged* The DICOMweb series query returns HTTP 200 with `Value` equal to `["1"]` for Number of Series Related Instances.
