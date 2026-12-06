# Release deliverables

Revision 1.3

The [packaging and distribution specification](21-commercial-delivery.md) defines clean-install checks, dependency inventory and owner-approved publishing.

| Deliverable | Required content |
| --- | --- |
| README and quickstart | Original image, overlay and CAD result, pipeline explanation, reproducible CLI commands, measured results with limitations and the tested footprint/thickness. |
| Results | Setup photo, instrument and reference evidence, G1/G2 results, feature errors, uncertainty and repeatability, thickness stress case, pixel/subpixel and fit comparisons, failure examples. |
| Architecture and contracts | Entry points, layered responsibilities, ADRs, file contracts, acceptance traceability and pinned dependencies. |
| Reproducible sample set | Three independently created reference part images, compatible profile, Work Area, verification/session provenance, archived rings, expected DXFs and reports. Clearly label synthetic or unverified examples. |
| Demo | 60–90 s showing capture, Work Area selection, overlay, DXF and independent measurement in FreeCAD. Include Work Area and clipping screenshots and measured processed-pixel counts. |
| CI and packages | Passing synthetic, offscreen and round-trip tests, lint, clean package build and install smoke tests. Record skips and separate hardware status. |

Before publication confirm the provenance of all code, assets and samples, review dependency licenses, include the MIT license for the project's own code, and check the product name for trademark conflicts. Experimental demonstrations state the measured limitations and gate status. The owner approves any physical accuracy claim.
