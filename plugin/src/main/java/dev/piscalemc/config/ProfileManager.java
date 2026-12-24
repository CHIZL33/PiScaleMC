package dev.piscalemc.config;

import org.bukkit.configuration.ConfigurationSection;
import org.bukkit.configuration.file.FileConfiguration;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;

/**
 * Loads, caches, hot-reloads, and switches between PiScaleMC profiles
 * ({@code vanilla-faithful} and {@code extreme}).
 *
 * <p>Thread-safe for concurrent reads from Folia region threads and async tasks.</p>
 */
public final class ProfileManager {

    public static final String PROFILE_VANILLA_FAITHFUL = "vanilla-faithful";
    public static final String PROFILE_EXTREME = "extreme";

    private final Map<String, ProfileConfig> profiles = new ConcurrentHashMap<>();
    private final AtomicReference<ProfileConfig> activeProfile;
    private final CopyOnWriteArrayList<Consumer<ProfileConfig>> changeListeners = new CopyOnWriteArrayList<>();

    public ProfileManager() {
        ProfileConfig vanilla = ProfileConfig.defaultVanillaFaithful();
        ProfileConfig extreme = ProfileConfig.defaultExtreme();
        profiles.put(PROFILE_VANILLA_FAITHFUL, vanilla);
        profiles.put(PROFILE_EXTREME, extreme);
        this.activeProfile = new AtomicReference<>(vanilla);
    }

    /**
     * Loads profiles from a Bukkit {@link FileConfiguration}.
     */
    public void loadFromBukkitConfig(FileConfiguration config) {
        Map<String, Map<String, Object>> parsed = new LinkedHashMap<>();
        ConfigurationSection profilesSection = config.getConfigurationSection("profiles");
        if (profilesSection != null) {
            for (String key : profilesSection.getKeys(false)) {
                ConfigurationSection section = profilesSection.getConfigurationSection(key);
                if (section != null) {
                    parsed.put(normalize(key), sectionToNestedMap(section));
                }
            }
        }
        String requestedActive = config.getString("active-profile", PROFILE_VANILLA_FAITHFUL);
        loadFromMaps(parsed, requestedActive);
    }

    /**
     * Pure-Java loader used by unit tests and Bukkit config delegation alike.
     */
    public void loadFromMaps(Map<String, Map<String, Object>> rawProfiles, String activeName) {
        Map<String, ProfileConfig> updated = new LinkedHashMap<>();
        ProfileConfig defaultVanilla = ProfileConfig.defaultVanillaFaithful();
        ProfileConfig defaultExtreme = ProfileConfig.defaultExtreme();

        updated.put(PROFILE_VANILLA_FAITHFUL, ProfileConfig.fromMap(
                PROFILE_VANILLA_FAITHFUL,
                rawProfiles != null ? rawProfiles.get(PROFILE_VANILLA_FAITHFUL) : null,
                defaultVanilla
        ));
        updated.put(PROFILE_EXTREME, ProfileConfig.fromMap(
                PROFILE_EXTREME,
                rawProfiles != null ? rawProfiles.get(PROFILE_EXTREME) : null,
                defaultExtreme
        ));

        if (rawProfiles != null) {
            for (Map.Entry<String, Map<String, Object>> entry : rawProfiles.entrySet()) {
                String normalized = normalize(entry.getKey());
                if (!updated.containsKey(normalized)) {
                    updated.put(normalized, ProfileConfig.fromMap(normalized, entry.getValue(), defaultVanilla));
                }
            }
        }

        profiles.clear();
        profiles.putAll(updated);

        String target = normalize(activeName);
        ProfileConfig chosen = profiles.getOrDefault(target, profiles.get(PROFILE_VANILLA_FAITHFUL));
        ProfileConfig previous = activeProfile.getAndSet(chosen);
        if (!chosen.equals(previous)) {
            notifyListeners(chosen);
        }
    }

    /**
     * Switches the active profile at runtime.
     *
     * @param profileName name of a loaded profile (case-insensitive)
     * @return {@code true} if the profile existed and is now active
     */
    public boolean switchProfile(String profileName) {
        String normalized = normalize(profileName);
        ProfileConfig target = profiles.get(normalized);
        if (target == null) {
            return false;
        }
        activeProfile.set(target);
        notifyListeners(target);
        return true;
    }

    public ProfileConfig getActiveProfile() {
        return activeProfile.get();
    }

    public String getActiveProfileName() {
        return activeProfile.get().name();
    }

    public ProfileConfig getProfile(String name) {
        return profiles.get(normalize(name));
    }

    public Set<String> getAvailableProfiles() {
        return Collections.unmodifiableSet(profiles.keySet());
    }

    public void addChangeListener(Consumer<ProfileConfig> listener) {
        if (listener != null) {
            changeListeners.add(listener);
        }
    }

    private void notifyListeners(ProfileConfig newProfile) {
        for (Consumer<ProfileConfig> listener : changeListeners) {
            listener.accept(newProfile);
        }
    }

    private static String normalize(String name) {
        return name == null ? PROFILE_VANILLA_FAITHFUL : name.trim().toLowerCase(Locale.ROOT);
    }

    private static Map<String, Object> sectionToNestedMap(ConfigurationSection section) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String key : section.getKeys(false)) {
            Object value = section.get(key);
            if (value instanceof ConfigurationSection child) {
                out.put(key, sectionToNestedMap(child));
            } else {
                out.put(key, value);
            }
        }
        return out;
    }
}
