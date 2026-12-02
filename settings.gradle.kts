pluginManagement {
    repositories {
        google()
        // Google Cloud's Maven Central mirror helps avoid transient 429s from
        // repo.maven.apache.org in CI; Maven Central remains the fallback.
        maven { url = uri("https://maven-central.storage-download.googleapis.com/maven2/") }
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        // Use the same mirror for dependencies, with central as fallback.
        maven { url = uri("https://maven-central.storage-download.googleapis.com/maven2/") }
        mavenCentral()
    }
}
rootProject.name = "Jarvis"
include(":app")
