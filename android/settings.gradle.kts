// The M.I.N.D phone app. Built right on the laptop - no Play Store account, no cloud build.
pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositories { google(); mavenCentral() }
}
rootProject.name = "MIND"
include(":app")
