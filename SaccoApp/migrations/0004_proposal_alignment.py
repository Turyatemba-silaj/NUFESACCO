from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('SaccoApp', '0003_alter_branch_branch_code_alter_member_member_no'),
    ]

    operations = [
        migrations.AddField(
            model_name='memberlogin',
            name='mfa_enabled',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='memberlogin',
            name='last_login_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='ChildAccount',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('child_full_name', models.CharField(max_length=255)),
                ('date_of_birth', models.DateField()),
                ('matures_on', models.DateField(blank=True, null=True)),
                ('restriction_status', models.CharField(default='restricted', max_length=255)),
                ('status', models.CharField(default='active', max_length=255)),
                ('guardian', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='childaccount_guardian_records', to='SaccoApp.member')),
                ('member', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='childaccount_member_records', to='SaccoApp.member')),
                ('deposit_account', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='childaccount_deposit_account_records', to='SaccoApp.depositaccount')),
            ],
        ),
        migrations.CreateModel(
            name='AccountHold',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reason', models.CharField(max_length=255)),
                ('held_amount', models.DecimalField(decimal_places=2, max_digits=20)),
                ('placed_at', models.DateTimeField()),
                ('released_at', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(default='held', max_length=255)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='accounthold_account_records', to='SaccoApp.depositaccount')),
                ('approved_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='accounthold_approved_by_records', to='SaccoApp.useraccount')),
            ],
        ),
        migrations.CreateModel(
            name='LoanCollateral',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('collateral_type', models.CharField(max_length=255)),
                ('description', models.TextField()),
                ('protected_reference', models.CharField(max_length=255)),
                ('valuation_amount', models.DecimalField(decimal_places=2, max_digits=20)),
                ('valued_at', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(default='registered', max_length=255)),
                ('application', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='loancollateral_application_records', to='SaccoApp.loanapplication')),
            ],
        ),
        migrations.CreateModel(
            name='LoanRecovery',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action_type', models.CharField(max_length=255)),
                ('follow_up_at', models.DateTimeField(blank=True, null=True)),
                ('outcome', models.TextField(blank=True)),
                ('occurred_at', models.DateTimeField()),
                ('approval', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loanrecovery_approval_records', to='SaccoApp.approvalrequest')),
                ('loan', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='loanrecovery_loan_records', to='SaccoApp.loanaccount')),
                ('recorded_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='loanrecovery_recorded_by_records', to='SaccoApp.useraccount')),
            ],
        ),
        migrations.CreateModel(
            name='LoanWriteOff',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('written_off_amount', models.DecimalField(decimal_places=2, max_digits=20)),
                ('effective_on', models.DateField()),
                ('reason', models.TextField()),
                ('approval', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='loanwriteoff_approval_records', to='SaccoApp.approvalrequest')),
                ('loan', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='loanwriteoff_loan_records', to='SaccoApp.loanaccount')),
            ],
        ),
        migrations.CreateModel(
            name='ShareTransaction',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('transaction_type', models.CharField(max_length=255)),
                ('quantity', models.PositiveIntegerField()),
                ('unit_price', models.DecimalField(decimal_places=2, max_digits=20)),
                ('value_date', models.DateField()),
                ('status', models.CharField(default='pending', max_length=255)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='sharetransaction_account_records', to='SaccoApp.depositaccount')),
                ('approval', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='sharetransaction_approval_records', to='SaccoApp.approvalrequest')),
                ('counter_account', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='sharetransaction_counter_account_records', to='SaccoApp.depositaccount')),
                ('journal', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='sharetransaction_journal_records', to='SaccoApp.journalentry')),
            ],
        ),
        migrations.AddConstraint(
            model_name='childaccount',
            constraint=models.CheckConstraint(condition=models.Q(('matures_on__isnull', True)) | models.Q(('matures_on__gte', models.F('date_of_birth'))), name='sacco_childaccount_maturity_check'),
        ),
        migrations.AddConstraint(
            model_name='accounthold',
            constraint=models.CheckConstraint(condition=models.Q(('held_amount__gt', 0)), name='sacco_accounthold_check'),
        ),
        migrations.AddConstraint(
            model_name='loancollateral',
            constraint=models.CheckConstraint(condition=models.Q(('valuation_amount__gte', 0)), name='sacco_loancollateral_check'),
        ),
        migrations.AddConstraint(
            model_name='loanwriteoff',
            constraint=models.CheckConstraint(condition=models.Q(('written_off_amount__gt', 0)), name='sacco_loanwriteoff_check'),
        ),
        migrations.AddConstraint(
            model_name='sharetransaction',
            constraint=models.CheckConstraint(condition=models.Q(('quantity__gt', 0)), name='sacco_sharetransaction_check'),
        ),
    ]
