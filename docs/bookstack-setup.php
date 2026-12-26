<?php
// Run by ./aeion up inside the BookStack container: one account for the index, its API token, and the webhook.
// Repeating it is safe: each object is found by its name, and a role you narrowed stays as you left it.
require '/app/www/vendor/autoload.php';
$app = require '/app/www/bootstrap/app.php';
$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();

use BookStack\Activity\Models\Webhook;
use BookStack\Api\ApiToken;
use BookStack\Permissions\PermissionsRepo;
use BookStack\Users\Models\Role;
use BookStack\Users\Models\User;
use BookStack\Users\UserRepo;
use Illuminate\Support\Facades\Hash;

$given = json_decode(getenv('AEION_DOCS_SETUP'), true) ?? [];
foreach (['admin_password', 'token_id', 'token_secret', 'hook'] as $name) {
    if (!is_string($given[$name] ?? null) || strlen($given[$name]) < 32) {
        fwrite(STDERR, "aeion-docs: $name is missing from .env\n");
        exit(1);
    }
}

// The first start creates a known administrator password. Replace it once, and never one that a person chose.
$admin = User::query()->where('email', '=', 'admin@admin.com')->first();
if ($admin && Hash::check('password', $admin->password)) {
    $admin->password = Hash::make($given['admin_password']);
    $admin->save();
}

// What this reader may see is what the index holds: narrow its role in BookStack to index less.
$role = Role::query()->where('display_name', '=', 'aeion-docs reader')->first()
    ?? app(PermissionsRepo::class)->saveNewRole(['display_name' => 'aeion-docs reader', 'description' => 'What the chat may find', 'permissions' => [
        'access-api', 'content-export', 'bookshelf-view-all', 'book-view-all', 'chapter-view-all', 'page-view-all',
        'book-create-all', 'book-delete-own', 'page-create-own', 'page-update-own', 'page-delete-own']]);
$reader = User::query()->where('email', '=', 'aeion-docs@localhost.test')->first()
    ?? app(UserRepo::class)->createWithoutActivity(['name' => 'aeion-docs', 'email' => 'aeion-docs@localhost.test', 'roles' => [$role->id]], true);

$token = ApiToken::query()->where('user_id', '=', $reader->id)->where('name', '=', 'aeion-docs')->first() ?? new ApiToken();
$token->forceFill(['name' => 'aeion-docs', 'token_id' => $given['token_id'], 'secret' => Hash::make($given['token_secret']),
    'user_id' => $reader->id, 'expires_at' => ApiToken::defaultExpiry()])->save();

$hook = Webhook::query()->where('name', '=', 'aeion-docs')->first() ?? new Webhook();
$hook->forceFill(['name' => 'aeion-docs', 'endpoint' => $given['hook'], 'timeout' => 3, 'active' => true])->save();
$hook->updateTrackedEvents(['page_create', 'page_update', 'page_delete', 'page_restore', 'page_move', 'chapter_delete', 'book_delete']);

// With a sign-in provider: who is new may write, and the group you named administers.
if (config('auth.method') === 'oidc') {
    $admins = Role::getSystemRole('admin');
    if (!$admins->external_auth_id) {
        $admins->external_auth_id = $given['admin_group'];
        $admins->save();
    }
    if (!setting('registration-role')) {
        setting()->put('registration-role', Role::query()->where('display_name', '=', 'Editor')->firstOrFail()->id);
    }
}
echo "BookStack is ready\n";
