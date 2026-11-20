"use client";

import { Tab, TabList, TabPanel, Tabs } from "react-aria-components";

import type { Capabilities, Profile, ResumeSummary } from "@/lib/types";

import { PersonalDetailsForm } from "./personal-details-form";
import { ResumesPanel } from "./resumes-panel";

export function ProfileTabs({
  resumes,
  profile,
  capabilities,
}: {
  resumes: ResumeSummary[];
  profile: Profile;
  capabilities: Capabilities;
}) {
  return (
    <Tabs>
      <TabList aria-label="Profile sections" className="tabs-list">
        <Tab id="resumes" className="tab">
          Resumes
        </Tab>
        <Tab id="personal" className="tab">
          Personal details
        </Tab>
      </TabList>
      <TabPanel id="resumes" className="tab-panel">
        <ResumesPanel resumes={resumes} capabilities={capabilities} />
      </TabPanel>
      <TabPanel id="personal" className="tab-panel">
        <PersonalDetailsForm profile={profile} />
      </TabPanel>
    </Tabs>
  );
}
