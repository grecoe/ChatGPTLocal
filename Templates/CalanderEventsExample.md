# Example calendar events

These 15 jobs are entirely synthetic: three per JobCode, covering remote,
onsite, and mixed work. Copy each **Title** and **Description** block separately
into a calendar event. Choose event dates/times within your testing date span;
the calendar supplies those values, not the description.

For DPC/MCDHH, each onsite or mixed example includes a 50-60-mile round trip:
50 miles activates one travel hour ($39.50) plus $35.00 mileage; 60 miles
activates 1.2 travel hours ($47.40) plus $42.00 mileage. This is the configured
formula, not a separately entered commute-time field. Hours covers interpreting
only; do not add commute time to Hours.

General's onsite/mixed examples also include 50 miles, but bill mileage only,
not travel time. The first two General jobs share one fictional billing customer
and consolidate together; the third uses a different fictional customer to
demonstrate separate invoices. BU/Harvard use zero mileage because their
allowances are unconfirmed; travel-time billing is disabled for those codes.

## BU

### Remote orientation

**Title**

```text
Billable: TEST BU - Remote orientation
```

**Description**

```text
JobCode: BU
JobType: remote
Hours: 2
Location: Remote
Description: Synthetic test: remote orientation interpreting.
```

### Onsite workshop

**Title**

```text
Billable: TEST BU - Onsite workshop
```

**Description**

```text
JobCode: BU
JobType: onsite
Hours: 3.5
Mileage: 0
Location: Example Campus
100 Example Avenue
Sampletown, MA 00000
Description: Synthetic test: onsite workshop interpreting with no mileage reimbursement.
```

### Mixed staff meeting

**Title**

```text
Billable: TEST BU - Mixed staff meeting
```

**Description**

```text
JobCode: BU
JobType: onsite
Hours: 4
OnSiteHours: 1.5
Mileage: 0
Location: Example Campus and remote
Description: Synthetic test: staff meeting with 2.5 remote hours and 1.5 onsite hours.
```

## MCDHH

### Remote appointment

**Title**

```text
Billable: TEST MCDHH - Remote appointment
```

**Description**

```text
JobCode: MCDHH
RequestId: 000101
JobType: remote
Hours: 2.5
Location: Remote
Description: Synthetic test: remote appointment interpreting.
```

### Onsite training with one travel hour

**Title**

```text
Billable: TEST MCDHH - Onsite training
```

**Description**

```text
JobCode: MCDHH
RequestId: 000102
JobType: onsite
Hours: 3
Mileage: 50
Location: Example Learning Center
200 Example Road
Sampletown, MA 00000
Description: Synthetic test: onsite training with a 50-mile round trip, one calculated travel hour, and mileage reimbursement.
```

### Mixed interpreting coverage with 1.2 travel hours

**Title**

```text
Billable: TEST MCDHH - Mixed interpreting coverage
```

**Description**

```text
JobCode: MCDHH
RequestId: 000103
JobType: onsite
Hours: 6
OnSiteHours: 2
Mileage: 60
Location: Example Learning Center and remote
Description: Synthetic test: coverage with four remote hours, two onsite hours, and a 60-mile round trip producing 1.2 calculated travel hours.
```

## DPC

### Remote planning meeting

**Title**

```text
Billable: TEST DPC - Remote planning meeting
```

**Description**

```text
JobCode: DPC
JobType: remote
Hours: 1.5
Location: Remote
Description: Synthetic test: remote planning meeting interpreting.
```

### Onsite evening event with one travel hour

**Title**

```text
Billable: TEST DPC - Onsite evening event
```

**Description**

```text
JobCode: DPC
JobType: onsite
Hours: 3.5
Mileage: 50
Location: Example Conference Center
300 Example Avenue
Sampletown, MA 00000
Description: Synthetic test: evening event interpreting with a 50-mile round trip, one calculated travel hour, and mileage reimbursement.
```

### Mixed community workshop with 1.2 travel hours

**Title**

```text
Billable: TEST DPC - Mixed community workshop
```

**Description**

```text
JobCode: DPC
JobType: onsite
Hours: 6
OnSiteHours: 2
Mileage: 60
Location: Example Community Center and remote
Description: Synthetic test: workshop with four remote hours, two onsite hours, and a 60-mile round trip producing 1.2 calculated travel hours.
```

## Harvard

### Remote seminar

**Title**

```text
Billable: TEST Harvard - Remote seminar
```

**Description**

```text
JobCode: Harvard
JobType: remote
Hours: 2
Location: Remote
Description: Synthetic test: remote seminar interpreting.
```

### Onsite lecture

**Title**

```text
Billable: TEST Harvard - Onsite lecture
```

**Description**

```text
JobCode: Harvard
JobType: onsite
Hours: 3
Mileage: 0
Location: Example University Lecture Hall
400 Example Road
Sampletown, MA 00000
Description: Synthetic test: onsite lecture interpreting with no mileage reimbursement.
```

### Mixed academic workshop

**Title**

```text
Billable: TEST Harvard - Mixed academic workshop
```

**Description**

```text
JobCode: Harvard
JobType: onsite
Hours: 4
OnSiteHours: 1
Mileage: 0
Location: Example University and remote
Description: Synthetic test: academic workshop with three remote hours and one onsite hour.
```

## General

### Remote customer meeting

**Title**

```text
Billable: TEST General - Remote customer meeting
```

**Description**

```text
JobCode: General
JobType: remote
Hours: 1.5
Location: Remote
Description: Synthetic test: remote customer meeting interpreting.
CustomerName: Example Community Services
CustomerAddress: 500 Example Lane
Suite 2
Sampletown, MA 00000
```

### Onsite customer training with mileage only

**Title**

```text
Billable: TEST General - Onsite customer training
```

**Description**

```text
JobCode: General
JobType: onsite
Hours: 2.5
Mileage: 50
Location: Example Training Room
600 Example Avenue
Sampletown, MA 00000
Description: Synthetic test: onsite customer training with a 50-mile round trip, mileage reimbursement, and no travel-time charge.
CustomerName: Example Community Services
CustomerAddress: 500 Example Lane
Suite 2
Sampletown, MA 00000
```

### Mixed customer workshop with mileage only

**Title**

```text
Billable: TEST General - Mixed customer workshop
```

**Description**

```text
JobCode: General
JobType: onsite
Hours: 4
OnSiteHours: 1.5
Mileage: 50
Location: Example Training Room and remote
Description: Synthetic test: customer workshop with 2.5 remote hours, 1.5 onsite hours, a 50-mile round trip, and no travel-time charge.
CustomerName: Example Community Services Northup
CustomerAddress: 500 Example Lane
Suite 2
Sampletown, MA 00000
```
